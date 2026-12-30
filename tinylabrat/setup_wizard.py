"""Three-screen private setup; all credentials stay in local password fields/files."""

import argparse
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

from slack_sdk.errors import SlackApiError

from .local import (
    LocalError,
    configure_local,
    connected_app_info,
    instance_lock,
    load_config,
    state_directory,
)
from .onboarding import PERMISSIONS, PI_NOTE, ROOT, creation_url
from .storage import StorageError
from .upgrade import prepare_directory


class SetupWizard:
    def __init__(self, root, directory=None):
        self.root = root
        self.directory = directory or state_directory()
        self.busy = False
        self.results = queue.Queue()
        self.app_token = tk.StringVar()
        self.bot_token = tk.StringVar()
        self.status = tk.StringVar()
        root.title("tinyLabRat — private setup")
        root.geometry("720x560")
        root.minsize(680, 540)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.frame = ttk.Frame(root, padding=28)
        self.frame.pack(fill="both", expand=True)
        try:
            saved = load_config(self.directory)
            connected = saved.app_token.startswith("xapp-") and (self.directory / "tasks.db").exists()
        except (LocalError, ValueError, OSError):
            connected = False
        self.page_saved() if connected else self.page_one()
        root.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("Connecting", "Please wait for the connection check to finish.")
        else:
            self.root.destroy()

    def clear(self, title, explanation):
        for child in self.frame.winfo_children():
            child.destroy()
        ttk.Label(self.frame, text=title, font=("Segoe UI", 20, "bold")).pack(anchor="w", pady=(0, 16))
        self.text(explanation)

    def text(self, value):
        ttk.Label(self.frame, text=value, wraplength=620, justify="left").pack(anchor="w", pady=(0, 16))

    def button(self, title, callback):
        ttk.Button(self.frame, text=title, command=callback).pack(anchor="w", pady=(0, 12))

    def bullets(self, *lines):
        self.text("\n\n".join("• " + line for line in lines))

    def show_permissions(self):
        messagebox.showinfo("Slack permissions", PERMISSIONS)

    def copy_manifest(self):
        if self.has_saved_connection():
            self.update_existing_app()
            return
        self.root.clipboard_clear()
        self.root.clipboard_append((ROOT / "slack-manifest-local.json").read_text(encoding="utf-8"))
        messagebox.showinfo("Copied", "In Slack: Paste a manifest → select all sample JSON → paste → Next.")

    def open_slack(self):
        if self.has_saved_connection():
            self.update_existing_app()
            return
        self.root.clipboard_clear()
        self.root.clipboard_append((ROOT / "slack-manifest-local.json").read_text(encoding="utf-8"))
        webbrowser.open(creation_url())

    def page_saved(self):
        self.clear("Ready to start", "Your Slack connection is already saved.")
        self.button("Start bot", self.start)
        self.button("Open Task Hub", lambda: self.identify_app("app_home"))
        self.bullets(
            "Keep the bot window open and this computer awake.",
            "Open tinyLabRat → Home for your Task Hub.",
        )
        self.button("Change connection keys", self.page_two)
        self.button("Update existing Slack app", self.update_existing_app)
        ttk.Label(self.frame, textvariable=self.status, wraplength=620).pack(anchor="w")

    def has_saved_connection(self):
        try:
            saved = load_config(self.directory)
            return saved.app_token.startswith("xapp-") and (self.directory / "tasks.db").exists()
        except (LocalError, ValueError, OSError):
            return False

    def update_existing_app(self):
        self.identify_app("app_update")

    def identify_app(self, destination):
        if self.busy:
            return
        self.busy = True
        self.status.set("Finding the exact Slack app used by your saved connection…")

        def work():
            try:
                self.results.put((destination, connected_app_info(self.directory)))
            except (LocalError, StorageError) as error:
                self.results.put((False, str(error)))
            except Exception:
                self.results.put(
                    (
                        False,
                        "Could not identify the connected app. Check your connection and try again.",
                    )
                )

        threading.Thread(target=work, daemon=True).start()

    def open_connected_settings(self, app):
        self.root.clipboard_clear()
        self.root.clipboard_append((ROOT / "slack-manifest-local.json").read_text(encoding="utf-8"))
        webbrowser.open(app["settings_url"])
        messagebox.showinfo(
            "Update existing Slack app",
            f"Connected app: {app['name']} ({app['app_id']})\n\nApp Manifest → JSON → Ctrl+A → Ctrl+V → Save Changes.\nThen open tinyLabRat → Home in Slack.\n\nUpdate this app; keep the same connection keys.",
        )

    def page_one(self):
        self.clear(
            "1 of 3 · Add to Slack",
            "Choose a testing or approved lab workspace.",
        )
        self.button("Copy settings & open Slack", self.open_slack)
        self.button("Already created the app? Connect it", self.page_two)
        self.bullets(
            "Choose Paste a manifest. Replace Demo App with Ctrl+A → Ctrl+V.",
            "Choose your workspace → Next → Create.",
            "OAuth & Permissions → Install to Workspace → Allow (or request approval).",
        )
        self.button("Copy settings again", self.copy_manifest)
        self.button("Review permissions", self.show_permissions)
        self.button("Need PI approval? Copy a short note", self.copy_note)
        self.button("Next →", self.page_two)

    def copy_note(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(PI_NOTE)
        messagebox.showinfo("Copied", "Approval note copied. Review it before sending it to your PI.")

    def page_two(self):
        self.clear("2 of 3 · Paste two keys", "Keep both keys private. Paste them only below.")
        self.button(
            "Open tinyLabRat settings",
            lambda: (
                self.update_existing_app()
                if self.has_saved_connection()
                else webbrowser.open("https://api.slack.com/apps")
            ),
        )
        for label, variable in [
            ("Bot User OAuth Token (xoxb-)", self.bot_token),
            ("App-level connection token (xapp-)", self.app_token),
        ]:
            ttk.Label(self.frame, text=label).pack(anchor="w")
            ttk.Entry(self.frame, textvariable=variable, show="•", width=80).pack(fill="x", pady=(4, 14))
            self.text(
                "• OAuth & Permissions → copy Bot User OAuth Token."
                if variable is self.bot_token
                else "• Basic Information → App-Level Tokens → Generate.\n• Add only connections:write: lets this app connect to Slack."
            )
        self.button("Connect →", self.connect)
        ttk.Label(self.frame, textvariable=self.status, wraplength=620).pack(anchor="w")
        self.button("Back", self.back)

    def back(self):
        if not self.busy:
            self.page_one()

    def connect(self):
        if self.busy:
            return
        app, bot = self.app_token.get().strip(), self.bot_token.get().strip()
        if not app.startswith("xapp-") or not bot.startswith("xoxb-"):
            self.status.set("Check the token fields: bot starts xoxb-, app-level starts xapp-.")
            return
        self.busy = True
        self.status.set("Verifying your bot token with Slack and saving the local connection…")

        def work():
            try:
                with instance_lock(self.directory):
                    team = configure_local(self.directory, app, bot)
                self.results.put((True, team))
            except (LocalError, StorageError) as error:
                self.results.put((False, str(error)))
            except SlackApiError:
                self.results.put(
                    (False, "Slack rejected the bot token. Check approval/installation and copy it again.")
                )
            except Exception:
                self.results.put(
                    (False, "Could not connect. Check internet access and the local data folder, then retry.")
                )

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            success, value = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if success in {"app_update", "app_home"}:
                self.status.set("")
                if success == "app_home":
                    webbrowser.open(value["home_url"])
                else:
                    self.open_connected_settings(value)
            elif success:
                self.app_token.set("")
                self.bot_token.set("")
                self.status.set("")
                self.page_three(value)
            else:
                self.status.set(value)
        self.root.after(100, self.poll)

    def page_three(self, team):
        self.clear(
            "3 of 3 · Ready to start",
            f"Workspace connected: {team}",
        )
        self.bullets(
            "Click Start bot.",
            "Invite @tinyLabRat to your project channel. Type /tinylabrat.",
        )
        self.button("Start bot", self.start)
        self.bullets(
            "Keep the bot window open; computer awake and online.",
            "Next time: open Start-tinyLabRat.cmd. No setup needed.",
        )

    def start(self):
        try:
            subprocess.Popen(
                [sys.executable, "-m", "tinylabrat.local", "run", "--data-dir", str(self.directory)],
                cwd=ROOT,
                creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0,
            )
        except OSError:
            messagebox.showerror(
                "Could not start", "Double-click Start-tinyLabRat.cmd in the project folder."
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=state_directory())
    args = parser.parse_args()
    directory = prepare_directory(args.data_dir)
    root = tk.Tk()
    SetupWizard(root, directory)
    root.mainloop()


if __name__ == "__main__":
    main()
