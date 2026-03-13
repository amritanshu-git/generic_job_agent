"""
Clear all resume/cover letter data under data/ except files linked to profiles.
Keeps: data/resumes/{username}_{profileName}.pdf (profile resume), data/resumes/{applicant_id}_master.pdf,
       data/resumes/{First_Last_Profile}_CoverLetter.pdf (from profile settings).
Deletes: everything else in data/resumes, all data/cover_letters, data/submitted_resumes, data/submitted.
"""
import os
import shutil
import database as db
import config

# Project root (parent of components/) so paths work regardless of cwd
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _sanitize(s, max_len=50):
    if not s or not isinstance(s, str):
        return "User" if s is None else ""
    for c in r'/\:*?"<>|':
        s = s.replace(c, "")
    s = s.strip().replace(" ", "_")[:max_len]
    return s or "Profile"


def _profile_cover_letter_basename(first_name: str, last_name: str, profile_name: str) -> str:
    first = _sanitize(first_name)
    last = _sanitize(last_name)
    profile = _sanitize(profile_name)
    return f"{first}_{last}_{profile}_CoverLetter.pdf"


def _profile_resume_basename(first_name: str, last_name: str, profile_name: str) -> str:
    """Same naming as profile_settings: username_profileName.pdf."""
    first = _sanitize(first_name)
    last = _sanitize(last_name)
    profile = _sanitize(profile_name)
    return f"{first}_{last}_{profile}.pdf"


def clear_data_except_profile_linked(verbose=False):
    """
    Delete all files under data/ that are not linked to a profile.
    Keeps only: {username}_{profileName}.pdf (profile resume), {applicant_id}_master.pdf,
    {First_Last_Profile}_CoverLetter.pdf in data/resumes.
    Deletes everything in data/cover_letters, data/submitted_resumes, data/submitted.
    Returns (num_files_deleted, num_dirs_removed).
    If verbose=True, prints each deleted path (for CLI).
    """
    _profile_ids, applicant_ids, cover_components = db.get_profile_linked_path_components()
    keep_basenames = set()
    for aid in applicant_ids:
        keep_basenames.add(f"{aid}_master.pdf")
    for first, last, pname in cover_components:
        keep_basenames.add(_profile_cover_letter_basename(first, last, pname))
        keep_basenames.add(_profile_resume_basename(first, last, pname))

    deleted = 0
    dirs_removed = 0
    data_dir = os.path.join(_ROOT, config.DATA_DIR)

    if not os.path.isdir(data_dir):
        if verbose:
            print(f"No data dir: {data_dir}")
        return 0, 0

    if verbose:
        print(f"Data dir: {data_dir}")
        print(f"Keeping in data/resumes: {sorted(keep_basenames)}")

    resumes_dir = os.path.join(data_dir, "resumes")
    if os.path.isdir(resumes_dir):
        for name in os.listdir(resumes_dir):
            if name not in keep_basenames:
                path = os.path.join(resumes_dir, name)
                if os.path.isfile(path):
                    os.remove(path)
                    deleted += 1
                    if verbose:
                        print(f"  Deleted: {path}")

    cover_dir = os.path.join(data_dir, "cover_letters")
    if os.path.isdir(cover_dir):
        for name in os.listdir(cover_dir):
            path = os.path.join(cover_dir, name)
            if os.path.isfile(path):
                os.remove(path)
                deleted += 1
                if verbose:
                    print(f"  Deleted: {path}")

    sub_res = os.path.join(data_dir, "submitted_resumes")
    if os.path.isdir(sub_res):
        for name in os.listdir(sub_res):
            path = os.path.join(sub_res, name)
            if os.path.isfile(path):
                os.remove(path)
                deleted += 1
                if verbose:
                    print(f"  Deleted: {path}")

    sub_base = os.path.join(data_dir, "submitted")
    if os.path.isdir(sub_base):
        if verbose:
            print(f"  Removing tree: {sub_base}")
        shutil.rmtree(sub_base)
        dirs_removed += 1

    return deleted, dirs_removed


if __name__ == "__main__":
    print("Clearing data folder (keeping profile-linked files)...")
    n, d = clear_data_except_profile_linked(verbose=True)
    print(f"Done: {n} file(s) deleted, {d} dir(s) removed.")
