from django.contrib import admin

from .models import OnCallAbsence, OnCallShift, OnCallTeam

admin.site.register(OnCallTeam)
admin.site.register(OnCallShift)
admin.site.register(OnCallAbsence)
