"""Job fetcher: pulls postings from public job-board APIs into the JobPosting table.

See JOB_DATA.md at the project root for how the data is stored and how to query it.

    from jobfinder import scraper
    scraper.refresh_all()                                   # company boards + Remotive + GitHub lists
    scraper.search_keyword_sources("data analyst", "Denver")  # keyed APIs, if configured
    scraper.start_keyword_search("data analyst", "Denver")    # same, on a background thread
    scraper.start_ratings(companies)                        # Glassdoor ratings, same way
"""
from .background import (  # noqa: F401
    keyword_search_due,
    keyword_search_status,
    ratings_due,
    ratings_running,
    start_keyword_search,
    start_ratings,
)
from .conf import resolve_keys  # noqa: F401
from .dedupe import mark_duplicates  # noqa: F401
from .refresh import (  # noqa: F401
    is_refreshing,
    refresh_all,
    refresh_boards,
    refresh_company_ratings,
    refresh_github_lists,
    refresh_in_background_if_stale,
    refresh_remotive,
    search_keyword_sources,
    start_first_download,
    sync_companies_file,
)
from .sites import SiteNotSupported, add_company_site, detect_board, remove_company_site  # noqa: F401
from .sources import configured_keyword_sources  # noqa: F401
