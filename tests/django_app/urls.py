from django.http import JsonResponse
from django.urls import path

from .models import User


def users(request):
    rows = User.objects.all()
    if request.GET.get("preload"):
        rows = rows.prefetch_related("posts")
    return JsonResponse({"users": [[p.title for p in u.posts.all()] for u in rows]})


def user(request, pk):
    return JsonResponse({"name": User.objects.get(pk=pk).name})


urlpatterns = [path("users", users), path("users/<int:pk>", user)]
