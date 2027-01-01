from django.core.signals import request_finished
from django.db import close_old_connections
from django.http import JsonResponse, StreamingHttpResponse
from django.urls import path

from .models import User


def users(request):
    rows = User.objects.all()
    if request.GET.get("preload"):
        rows = rows.prefetch_related("posts")
    return JsonResponse({"users": [[p.title for p in u.posts.all()] for u in rows]})


def user(request, pk):
    return JsonResponse({"name": User.objects.get(pk=pk).name})


def stream(request):
    def rows():
        yield User.objects.get(pk=request.GET["pk"]).name

    return StreamingHttpResponse(rows())


def astream(request):
    async def rows():
        yield (await User.objects.aget(pk=request.GET["pk"])).name

    return StreamingHttpResponse(rows())


def stray_finish(request):
    User.objects.first()
    # as Django's test client does, or the signal closes the test's connection
    request_finished.disconnect(close_old_connections)
    try:
        request_finished.send(sender=None)  # as a response closed twice does
    finally:
        request_finished.connect(close_old_connections)
    return JsonResponse({"name": User.objects.first().name})


urlpatterns = [
    path("users", users),
    path("users/<int:pk>", user),
    path("stream", stream),
    path("astream", astream),
    path("stray_finish", stray_finish),
]
