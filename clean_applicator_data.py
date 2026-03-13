"""
Clean applicator data: clear application logs, failure logs, apply URLs.
Then clear all data folder (resumes, cover letters) except profile-linked files.
Keeps job records and all user profile data (applicants, applicant_profiles).
"""
import database as db
from components import data_cleanup


def main():
    # 1. Clear applicator fields in jobs table
    n = db.clear_applicator_data()
    print(f"Cleared applicator fields (failure_log, application_log, apply_url_*, date_applied) for {n} job(s).")

    # 2. Clear data folder except profile-linked (resumes, cover letters, submitted)
    deleted, dirs = data_cleanup.clear_data_except_profile_linked()
    print(f"Cleared data folder: {deleted} file(s), {dirs} dir(s) removed. Profile-linked files kept.")

    print("Done. Jobs and profile data (applicants, profiles) unchanged.")


if __name__ == "__main__":
    main()
