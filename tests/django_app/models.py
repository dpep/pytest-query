from django.db import models


class Timestamped(models.Model):
    created = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        abstract = True


class User(Timestamped):
    name = models.CharField(max_length=50)

    class Meta:
        db_table = "users"


class Admin(User):
    class Meta:
        proxy = True


class Tag(models.Model):
    name = models.CharField(max_length=50)

    class Meta:
        db_table = "tags"


class Post(models.Model):
    user = models.ForeignKey(User, related_name="posts", on_delete=models.CASCADE)
    title = models.CharField(max_length=50)
    tags = models.ManyToManyField(Tag)

    class Meta:
        db_table = "posts"


class Order(models.Model):
    user = models.ForeignKey(User, related_name="orders", on_delete=models.CASCADE)
    total = models.IntegerField(default=0)
    status = models.CharField(max_length=20, default="new")

    class Meta:
        db_table = "orders"


class Payment(models.Model):
    order = models.ForeignKey(Order, related_name="payments", on_delete=models.CASCADE)
    amount = models.IntegerField()

    class Meta:
        db_table = "payments"


class Report(models.Model):
    class Meta:
        db_table = 'reporting"."orders'  # Django's way to put a table in another schema
        managed = False


def checkout(user, total=10):
    """users: 1 read; orders: 1 insert, 1 update; payments: 1 insert."""
    user = User.objects.get(pk=user.pk)
    order = Order.objects.create(user=user, total=total)
    Payment.objects.create(order=order, amount=total)
    Order.objects.filter(pk=order.pk).update(status="paid")
    return order
