"""Shared response conventions, path-only logging and an optional dev limiter."""

from functools import wraps
from hashlib import sha256
import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

from config.stack_v2 import STACK_VERSION


def json_response(body, status=200):
    return JsonResponse(body, safe=isinstance(body, dict), status=status, json_dumps_params={"allow_nan": False})


def error(code, message, status):
    return json_response({"error": {"code": code, "message": message}}, status)


class RequestMetadata:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        response["X-Stack-Version"] = str(STACK_VERSION)
        logging.getLogger("soil.requests").info("%r %.1fms", request.path, (time.perf_counter() - start) * 1000)
        return response


def endpoint(*, throttle=False):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method != "GET":
                response = error("method_not_allowed", "Use GET for this endpoint.", 405)
                response["Allow"] = "GET"
                return response
            limit = settings.SOIL_REQUESTS_PER_MINUTE if throttle else 0
            if limit > 0:
                # Fixed windows, per worker with Django's default in-memory cache. Do
                # not trust a client-supplied forwarding header or store an IP in logs.
                ip = sha256(request.META.get("REMOTE_ADDR", "").encode()).hexdigest()
                minute, elapsed = divmod(int(time.time()), 60)
                key = f"soil:{view.__name__}:{minute}:{ip}"
                if not cache.add(key, 1, timeout=61):
                    try:
                        count = cache.incr(key)
                    except ValueError:  # Evicted between add and incr.
                        cache.add(key, 1, timeout=61)
                        count = 1
                    if count > limit:
                        response = error("throttled", "Too many requests. Try again shortly.", 429)
                        response["Retry-After"] = str(60 - elapsed)
                        return response
            return view(request, *args, **kwargs)
        return wrapped
    return decorator
