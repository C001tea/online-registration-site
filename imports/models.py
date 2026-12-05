from django.db import models

from bookings.models import Company


class SalonClient(models.Model):
    """Клиент, перенесённый из другой программы (Altegio, Excel), со статистикой оттуда.

    Клиентская база TimePoint строится из записей; перенесённые клиенты без записей у нас
    видны в «Клиентах» благодаря этой таблице, а их визиты и сумма из старой программы
    прибавляются к статистике.
    """
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='imported_clients')
    phone = models.CharField(max_length=20)
    name = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    birthday = models.DateField(null=True, blank=True)
    visits = models.PositiveIntegerField(default=0)
    spent = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    first_visit = models.DateField(null=True, blank=True)
    last_visit = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=20, default='import')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['company', 'phone'], name='unique_salon_client_phone')]

    def __str__(self):
        return f'{self.name} {self.phone}'
