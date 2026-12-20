from django.test import TestCase

from pytest_query import assert_no_n_plus_one, assert_queries
from tests.django_app.models import Post, User


class UsersTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in ("ada", "bob"):
            Post.objects.create(user=User.objects.create(name=name), title="hi")

    def test_preloaded(self):
        with assert_no_n_plus_one(), assert_queries(exactly=2):
            for user in User.objects.prefetch_related("posts"):
                list(user.posts.all())
