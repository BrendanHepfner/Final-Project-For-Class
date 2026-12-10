"""The words around a job's resume match: its rating, the skills sentence and skill names.
Used by templates/jobfinder/_job_fit.html (search panel) and job_detail.html."""
from django import template

register = template.Library()

# (lowest score that earns it, what it's called), best first
MATCH_WORDS = [(75, "Great match"), (55, "Good match"), (35, "Fair match"), (0, "Low match")]
# How many skills the search panel lists
SHOW_HAVE, SHOW_MISSING = 8, 6

# Skills whose usual spelling isn't just "Each Word Capitalized"
SPELLINGS = {name.lower(): name for name in """
C++|C#|JavaScript|TypeScript|PHP|MATLAB|SQL|HTML|CSS|Node.js|FastAPI|.NET|Next.js|GraphQL|gRPC|REST API|
AWS|GCP|CI/CD|GitHub Actions|PostgreSQL|MySQL|MongoDB|NumPy|SciPy|scikit-learn|TensorFlow|PyTorch|OpenCV|
NLP|LLM|Power BI|ROS|SLAM|LiDAR|RTOS|FPGA|VHDL|PCB Design|KiCad|SolidWorks|CATIA|Siemens NX|AutoCAD|ANSYS|
FEA|CFD|LabVIEW|GNC|RF|DSP|CAD|GD&T|3D Printing|CNC|DO-178|MIL-STD|HubSpot|CRM|B2B|SaaS|SEO|ZoomInfo
""".replace("\n", "").split("|")}
SPELLINGS["ros2"] = "ROS 2"


@register.filter
def skill_name(skill):
    """How to show a skill: "sql" -> "SQL", "javascript" -> "JavaScript",
    "machine learning" -> "Machine Learning". One typed with capitals is left as typed."""
    skill = str(skill)
    if skill.lower() in SPELLINGS:
        return SPELLINGS[skill.lower()]
    if skill != skill.lower():
        return skill
    return " ".join(word[:1].upper() + word[1:] for word in skill.split(" "))


@register.simple_tag
def skill_summary(have, missing):
    """The skills of one job next to the resume, ready to show."""
    have, missing = list(have), list(missing)
    total = len(have) + len(missing)
    if total:
        sentence = f"You have {len(have)} of {total} skill{'' if total == 1 else 's'} this job asks for."
    else:
        sentence = "This job doesn't list specific skills."
    return {"sentence": sentence, "have": have, "missing": missing, "has_skills": bool(total)}


@register.simple_tag
def match_summary(fit):
    score = round(fit["score"])
    # The sentence counts what is listed, so it agrees with what's on screen.
    summary = skill_summary(list(fit["skills_matched"])[:SHOW_HAVE], list(fit["skills_missing"])[:SHOW_MISSING])
    return {**summary, "score": score,
            "word": next(word for lowest, word in MATCH_WORDS if score >= lowest)}
