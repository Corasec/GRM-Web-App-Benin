from django.conf import settings


def settings_vars(request):
    return {
        "OTHER_LANGUAGES": settings.OTHER_LANGUAGES,
        # Optional OpenAI analysis (aggregated figures only): its buttons are hidden without a key.
        "AI_INSIGHT_ENABLED": bool(getattr(settings, "OPENAI_API_KEY", "")),
    }
