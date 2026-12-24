source venv/Scripts/activate
waitress-serve --listen=127.0.0.1:8000 hangar13.wsgi:application
read -r _
