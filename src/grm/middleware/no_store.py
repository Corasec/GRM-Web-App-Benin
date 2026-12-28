from django.utils.cache import add_never_cache_headers


class NeverCacheMiddleware:
    """
    Every page and API answer is computed for the moment and the account: none may be kept by the
    phone, the browser or a proxy. Without these headers the HTTP cache of the mobile app (OkHttp,
    inside React Native) served old issue lists and histories without asking the server (new
    issues missing, steps missing, even after a new login). Static files and media are served by
    nginx with their own headers; a view setting its own Cache-Control keeps it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not response.has_header("Cache-Control"):
            add_never_cache_headers(response)
            response["Pragma"] = "no-cache"
        return response
