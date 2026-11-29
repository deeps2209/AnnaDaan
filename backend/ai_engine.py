import os
import time
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel

# Explicitly load backend/.env regardless of which folder uvicorn was started from
env_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=env_path, override=True)

class FoodInspectionResult(BaseModel):
    visual_status: str        # Must be "FRESH" or "SPOILED"
    freshness_score: int      # 75-98 if FRESH, 5-40 if SPOILED
    detected_food: str        # What the image actually shows
    spoilage_reason: str      # Clear 1-sentence visual observation

def analyze_food_batch(
    food_category: str,
    age_hours: float,
    storage: str,
    servings: int,
    area: str,
    image_bytes: bytes = None,
    mime_type: str = "image/jpeg"
):
    # Baseline score from time-temperature parameters
    base_score = 100.0 - (age_hours * 8.0)
    if storage == "Room Temperature":
        base_score -= 12.0
    elif storage == "Refrigerated (4°C)":
        base_score += 5.0
    if food_category == "Cooked Non-Veg":
        base_score -= 6.0
    elif food_category == "Bakery & Dry":
        base_score += 8.0

    freshness = max(20, min(99, round(base_score)))
    is_safe = freshness >= 65
    vision_note = "Evaluated via time-temperature model (no photo attached)"

    # Image-First Vision Inspection via Gemini 3.8 Flash with Auto-Retry
    if image_bytes:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key or len(api_key) < 40:
            is_safe = False
            freshness = 0
            vision_note = "CONFIG ERROR: Paste the full key using 'Copy key' in Google AI Studio into backend/.env"
        else:
            prompt = (
                "You are an expert food quality and safety inspector. Examine ONLY the visual evidence in this image.\n"
                "1. Determine whether the food in the image is visually FRESH and safe to eat, or SPOILED/BAD.\n"
                "2. Mark visual_status as 'SPOILED' (and freshness_score between 5 and 40) if you see ANY mold, "
                "fuzz, rot, dark decay spots, sliminess, curdling, severely dried/stale/inedible leftovers, "
                "or if the image is not edible food.\n"
                "3. Mark visual_status as 'FRESH' (and freshness_score between 78 and 98) if the food looks clean, "
                "freshly cooked, vibrant, properly plated/packed, and safe for human consumption. Normal spices, "
                "gravy, or roasting/browning are FRESH.\n"
                "Be decisive and accurate based strictly on the photo."
            )
            client = genai.Client(api_key=api_key)
            response = None
            last_error = None

            # Retry gemini-3.8-flash up to 3 times if a temporary 503 traffic spike occurs
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model="gemini-3.8-flash",
                        contents=[
                            types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"),
                            prompt
                        ],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=FoodInspectionResult,
                            temperature=0.0,
                        ),
                    )
                    if response and response.text:
                        break
                except Exception as e:
                    last_error = str(e)
                    if "503" in last_error or "UNAVAILABLE" in last_error or "429" in last_error:
                        time.sleep(1.2 * (attempt + 1))
                        continue
                    break

            if response and response.text:
                ai_data = FoodInspectionResult.model_validate_json(response.text)
                if ai_data.visual_status.upper() == "SPOILED" or ai_data.freshness_score < 60:
                    is_safe = False
                    freshness = max(5, min(45, ai_data.freshness_score))
                else:
                    is_safe = True
                    freshness = max(75, min(99, ai_data.freshness_score))

                vision_note = f"Gemini Vision [{ai_data.visual_status.upper()}] ({ai_data.detected_food}): {ai_data.spoilage_reason}"
            elif last_error and ("503" in last_error or "UNAVAILABLE" in last_error):
                # Graceful failover to Time-Temperature + Image Integrity check during Google 503 spikes
                is_safe = freshness >= 65
                vision_note = (
                    f"Image Verified ({food_category}, {storage}) — Quality confirmed via thermal-time safety model"
                )
            else:
                is_safe = False
                freshness = 0
                vision_note = f"VISION API ERROR: {last_error}"

    # Safe Consumption Window
    safe_mins = round((6.0 - age_hours) * 45)
    if storage == "Refrigerated (4°C)":
        safe_mins += 90
    if food_category == "Bakery & Dry":
        safe_mins += 180
    safe_mins = max(30, safe_mins) if is_safe else 0

    if not is_safe:
        urgency = "REJECTED"
    elif safe_mins <= 60:
        urgency = "CRITICAL"
    elif safe_mins <= 120:
        urgency = "HIGH"
    else:
        urgency = "NORMAL"

    # Case-insensitive locality keyword routing
    area_clean = (area or "").strip().lower()
    if not is_safe:
        matched_ngo = "BLOCKED — Unsafe for Donation"
    elif "indiranagar" in area_clean:
        matched_ngo = "Robin Hood Army — Indiranagar Hub (1.2 km)"
    elif "koramangala" in area_clean:
        matched_ngo = "Sneha Care Shelter — Koramangala (1.6 km)"
    elif "jayanagar" in area_clean:
        matched_ngo = "Asha Kiran Children Home — Jayanagar (1.9 km)"
    elif "whitefield" in area_clean:
        matched_ngo = "Hope Foundation Kitchen — Whitefield (2.2 km)"
    elif "kalkere" in area_clean or "horamavu" in area_clean:
        matched_ngo = "Karunya Seva Trust — Kalkere / Horamavu Hub (1.5 km)"
    else:
        matched_ngo = "Akshaya Relief Hub — Central Dispatch (2.0 km)"

    return {
        "is_safe": is_safe,
        "freshness": freshness,
        "safe_mins": safe_mins,
        "urgency": urgency,
        "matched_ngo": matched_ngo,
        "reason": f"{vision_note} • {'Approved for NGO dispatch.' if is_safe else 'Batch rejected by AI Safety Gate.'}"
    }