git fetch
git reset --hard origin/feature/client-ip
source venv/Scripts/activate
pip install -r requirements.txt
py manage.py migrate
