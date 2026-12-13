# DocGuard

DocGuard is a Windows desktop app that keeps company documents encrypted and records who
changed what, and when. Employees open and edit documents through DocGuard, in the Word and
Excel they already use. A stored file that is uploaded or copied elsewhere is unreadable.

![Document list](docs/images/documents.png)

> **Status: work in progress.** The encrypted vault, editing and history work. Do not store
> your only copy of a document in it yet: there is no key backup, so losing the Windows
> account means losing the documents. The files in the repository root are the previous
> version and will be removed once the rebuild replaces them.

## What it does

- **Encrypted storage.** Every version is encrypted with AES-256-GCM. The key is protected by
  Windows (DPAPI) and tied to the Windows account that runs DocGuard.
- **Controlled editing.** Opening a document gives one person a temporary working copy. Each
  save becomes a new encrypted version. Closing the file deletes the copy.
- **History for administrators.** Who opened and saved each version, what text or cells
  changed, and one-click restore. Nothing is overwritten.
- **Tamper detection.** Altered, swapped or missing files fail the integrity check, and so do
  edited or deleted log entries.
- **Email alerts.** Optional emails through Resend when stored data was altered, an account
  is locked, or an unprotected copy is exported. Set them up on the admin's Alerts page.
- **Crash recovery.** Saved work left behind by a crash is stored at the next start.
- **PDF viewing.** PDFs are view-only and shown from memory, never written to disk.

![Version history](docs/images/history.png)

## Try it

You need Windows and Python 3.12 or later. Editing needs Word and Excel, or other programs
that open `.docx` and `.xlsx` files.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\python -m docguard --demo
```

Demo mode uses sample people and documents in its own folder. The sign-in page lists the
accounts. Leave out `--demo` to create a real vault in `%LOCALAPPDATA%\DocGuard`.

For email alerts, copy `.env.example` to `.env`, add your Resend API key, restart DocGuard and
choose the recipient on the Alerts page. Git ignores `.env`.

Run the checks with `.venv\Scripts\ruff check` and `.venv\Scripts\pytest`.

## How it works

```mermaid
flowchart LR
    UI[PySide6 interface] --> Accounts
    UI --> Documents
    UI --> Editing
    Editing -- temporary copy --> Office[Word or Excel]
    Office -- saves --> Editing
    Editing -- new version --> Documents
    Documents -- AES-256-GCM --> Vault[(Encrypted files)]
    Accounts --> DB[(SQLite)]
    Documents --> DB
    Documents --> Audit[Audit log, HMAC chain]
    Audit --> DB
```

| Module | Responsibility |
|---|---|
| `crypto.py` | Key protection and authenticated encryption |
| `accounts.py` | Users, PINs (scrypt), lockout, permissions |
| `documents.py` | Vault, versions, restore, export, sending |
| `editing.py` | Working copies, save detection, crash recovery |
| `audit.py` | Activity log that reveals changes |
| `alerts.py` | Regular tamper checks and email alerts |
| `formats.py` | Reading, comparing and watermarking files |
| `ui/` | The interface; it holds no security rules |

Permissions are enforced in the services, not by hiding buttons.

## What it does not protect against

- **A document that is open.** Word needs a readable file, so a working copy exists while
  someone edits. It could be copied then, or saved elsewhere with "Save As". The log shows who
  had it open.
- **Screenshots, photos and copied text.**
- **Copies that were never added**, or that an administrator exported.
- **Someone who controls the Windows account.** Any program running as that account can ask
  Windows for the key, and can delete files.
- **Removal of the newest log entries.** Changes inside the log are detected, but cutting off
  its end is not.

## Not finished yet

- Delivery of sent documents: "Send" prepares and records a watermarked copy only
- Removal of the previous version's files
