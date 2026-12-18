from django.shortcuts import render

# Create your views here.


async def index(request):
    context = {
        "username": (
            request.user.username if request.user.is_authenticated else "stranger"
        ),
    }
    return render(request, "community/index.html", context)


def page_400(request, exception):
    return render(request, "400.html", {}, status=400)


def page_403(request, exception):
    return render(request, "403.html", {}, status=403)


def page_404(request, exception):
    return render(request, "404.html", {}, status=404)


def page_500(request):
    return render(request, "500.html", {}, status=500)


def page_503(request):
    return render(request, "503.html", {}, status=503)
