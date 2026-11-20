from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import services
from .forms import ResumeEditForm, ResumeUploadForm
from .models import Resume


@login_required
def resume_upload(request):
    """/documents/resume/upload/ - upload a resume; it's parsed and used for match scores."""
    form = ResumeUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            resume = services.create_resume(request.user, form.cleaned_data["document"], form.cleaned_data["name"])
        except services.ResumeError as e:
            form.add_error("document", str(e))
        else:
            messages.success(request, "Resume uploaded and parsed. Check the details below; "
                                      "search results now show how well each job fits it.")
            return redirect(resume)
    return render(request, "documents/resume_upload.html", {"form": form})


def _own(request, pk):
    return get_object_or_404(Resume, pk=pk, user=request.user)


@login_required
def resume_detail(request, pk):
    """/documents/resume/<pk>/ - what was parsed out of a resume; fix skills/years here."""
    resume = _own(request, pk)
    form = ResumeEditForm.for_resume(resume, request.POST or None)
    if request.method == "POST" and form.is_valid():
        resume.name = form.cleaned_data["name"]
        services.update_profile(resume, form.updated_profile(resume.profile))
        messages.success(request, "Resume details saved.")
        return redirect(resume)
    return render(request, "documents/resume_detail.html", {
        "resume": resume, "form": form, "profile": resume.profile or {},
    })


@login_required
@require_POST
def resume_reparse(request, pk):
    resume = _own(request, pk)
    services.reparse(resume)
    messages.success(request, "Resume parsed again." + (" Your manual edits were replaced." if resume.edited else ""))
    return redirect(resume)


@login_required
@require_POST
def resume_skill(request, pk):
    """POST /documents/resume/<pk>/skill/ - add (action=add) or remove (action=remove) one
    skill. The skill chips in search and on job pages call this with fetch() and get JSON
    back; a plain form post redirects to `next`."""
    resume = _own(request, pk)
    action = request.POST.get("action")
    wants_json = "application/json" in request.headers.get("Accept", "")
    try:
        if action not in ("add", "remove"):
            raise services.ResumeError("Unknown action.")
        skill = services.set_skill(resume, request.POST.get("skill"), have=action == "add")
    except services.ResumeError as e:
        if wants_json:
            return JsonResponse({"error": str(e)}, status=400)
        messages.error(request, str(e))
        return redirect(resume)

    from jobfinder.matching import resume_skills

    if action == "add":
        message = f"Added “{skill}” to your skills."
    else:
        message = f"Removed “{skill}” from your skills."
    if wants_json:
        return JsonResponse({"skill": skill, "have": action == "add", "message": message,
                             "skills": sorted(resume_skills(resume))})
    messages.success(request, message)
    nxt = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(resume)


@login_required
@require_POST
def resume_make_primary(request, pk):
    resume = _own(request, pk)
    services.make_primary(resume)
    messages.success(request, f"Search will now score jobs against “{resume.name}”.")
    return redirect(request.POST.get("next") or resume)


@login_required
@require_POST
def resume_delete(request, pk):
    resume = _own(request, pk)
    name = resume.name
    services.delete_resume(resume)
    messages.success(request, f"Deleted “{name}”.")
    return redirect("jobfinder:user_information")


@login_required
def resume_file(request, pk):
    """The original file, for its owner only (resumes are never public media)."""
    resume = _own(request, pk)
    if not resume.file:
        raise Http404
    try:
        handle = resume.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    return FileResponse(handle, as_attachment=False, filename=resume.filename)
