git fetch
git reset --hard origin/main
source venv/Scripts/activate
pip install -r requirements.txt
py manage.py migrate
