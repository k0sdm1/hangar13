git fetch
git reset --hard origin/dev
source venv/Scripts/activate
pip install -r requirements.txt
py manage.py migrate
