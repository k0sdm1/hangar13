source venv/Scripts/activate
python manage.py shell

from apps.accounts.models import CustomUser
user = CustomUser.objects.get(username="Br1ghtP3ssimist")
user.is_staff = True
user.is_admin = True
user.save()
exit()
