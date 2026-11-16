from django.contrib.auth.decorators import login_required
from django.shortcuts import render


@login_required
def resume_upload(request):
    return render(request, "documents/resume_upload.html")
