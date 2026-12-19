from django.db import migrations

# Seeded so the menu > projects links resolve from the first migrate.
# Summaries for the two non-site projects are placeholders — edit them
# in the admin (or here) once the briefs are ready.
PROJECTS = [
    {
        "code": "hangar13",
        "title": "Hangar-13",
        "summary": (
            "The facility you are standing in right now: this very site — "
            "the member roster, the rules, the GTNH gate and all of it "
            "built in Django between transmissions."
        ),
        "template": "community/projects/hangar13.html",
    },
    {
        "code": "pessimistic_things",
        "title": "Pessimistic Things",
        "summary": (
            "Dossier pending classification — the brief for this project "
            "has not been filed yet. Check menu > projects for updates."
        ),
        "template": "community/projects/pessimistic_things.html",
    },
    {
        "code": "imex",
        "title": "ImEx",
        "summary": (
            "Dossier pending classification — the brief for this project "
            "has not been filed yet. Check menu > projects for updates."
        ),
        "template": "community/projects/imex.html",
    },
]


def seed_projects(apps, schema_editor):
    Project = apps.get_model("community", "Project")
    for data in PROJECTS:
        Project.objects.update_or_create(code=data["code"], defaults=data)


def unseed_projects(apps, schema_editor):
    Project = apps.get_model("community", "Project")
    Project.objects.filter(code__in=[p["code"] for p in PROJECTS]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("community", "0003_project"),
    ]

    operations = [
        migrations.RunPython(seed_projects, unseed_projects),
    ]
