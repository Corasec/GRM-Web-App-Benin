"""Records the use of the dashboard (``last_seen``, throttled): see ``authentication.activity``."""

from authentication.activity import mark_seen


class LastSeenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            mark_seen(user)
        return self.get_response(request)
