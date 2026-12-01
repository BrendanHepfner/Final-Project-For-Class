<Folder layout>

accounts/            custom user model, sign up / log in
documents/           resume upload and parsing
jobfinder/           job search, saved jobs, scraper/ (job sources), matching/ (resume match scores)
django_project/      settings and root URLs (settings_exe.py is for the .exe)
templates/           all HTML templates, one folder per app
static/              CSS, JavaScript, icons, and vendor/ (Bootstrap, fonts)
docs/                project proposal, prototype screenshot, presentation diagram, logo
JOB_DATA.md          how job data is fetched, stored and scored
build_exe.bat, launcher.py, requirements-exe.txt   build the Windows .exe
db.sqlite3, media/   local only (git-ignored)



<Sprint 3>

Ben: Work on speeding up the job scrapers, and other aspects of the website. Find a way for it to scrape incrementally to keep times down. Add industry to the filter. Look into make the pages more responsive even if the data has not loaded in yet.

Brendan: Re-organize the folder structure without messing up any of our current code. Try to keep like items together and remove unneeded items. Double check that nothing needs a file or folder before you delete it. Fix the autofill for job title on the search jobs page.

Jace: Find a lot more companies so that the scraper finds more jobs from these companies. Add these to the json list of companies. Talk to Ben, he knows more about it. Also, look into some accessibility features that we will need.



<Sprint 2>
Sprint suggested jobs:

Ben: Work on getting a scraper or API for the data, and make sure the database can store the scraped data, and write up how to access it.

Thomas: Work on the front end, and make the new data displayable and accessable for the user. Also work on cleaning up CSS. Create .exe file and pre-release for the web app.

Jace: Improve the filtering to make sure the user can filter for what specific things are important to them in a timely manner. Also try to add some sort of acronym recognizer for job titles/types and locations.




<Sprint 1>
Hey guys, here's what i'm thinking for this sprint. If anyone has any suggestions just let me know.

Brendan: setup the Django framework according to the diagram Thomas prepared for the presentation. See if you can get Github pages set up, even if it's just blank for now. Make sure to include all of the views and templates we will need, but don't worry about styling or implementation.

Thomas: Create the basic user interface and style it. We don't need anything crazy just yet, but feel free to style it however you'd like. At least style the login page, home page, and user information page (holds their resumes and other personal information). Add the necessary buttons to switch between tabs or whatever else you might find important.

Jace: Implement the user information storage and account/login functionality. We at least need to be able to store user resumes as PDFs and their personal information as plain text. *** Also, see if you can get UM's Claude API key prepared, but DO NOT push it to Github. We'll have to figure out a way to serve the API key without it being visible on Github; see if you can find a way to do this, but it's not super important as of right now.

Everyone: feel free to make any decisions along the way however you see fit. Just make sure to notify everyone of any important decisions you make, either through the text chat or through descriptive pull requests on Github.

Just to keep in the spirit of Scrum, do not push to main unless it is a very small change. Create a Github branch, push to your own branch and open a pull request. I will review and commit pull requests daily and deal with any merge conflicts that might come up. If something is urgent, just text the chat and I can get it committed, otherwise i'll be checking for pull requests intermittently throughout the day. If I don't respond soon enough feel free to commit the pull request yourself, but just make sure everything goes through a pull request, not pushed directly to main.
