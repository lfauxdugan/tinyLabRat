# Legacy upgrade identifiers

The primary source folder is **tinyLabRat**, the Python package is **tinylabrat**, and the Windows data folder is **%LOCALAPPDATA%\tinyLabRat**. Use **Start-tinyLabRat.cmd**, **Setup-tinyLabRat.cmd**, and **/tinylabrat**.

Old launcher names are archived here as redirects. Old Python module imports are retired. The runtime temporarily accepts the old slash command so an existing Slack installation can continue until its updated manifest is saved; new manifests declare only /tinylabrat.

On Windows, the stopped legacy data folder is moved in full on first launch, including tasks, keys, backups, cached installers, and installed runtime. Its old location becomes a directory junction to the new folder so existing Python registry and virtual-environment references remain valid. This is an alias, not a second copy of the database. Existing settings and runtime records are updated atomically. Conflicting or running installations are not merged/moved.

No migration connects to Slack, reinstalls packages, or changes access permissions. The source directory and the computer-local data directory are independent; the launcher upgrades data on each computer when it is next run. Custom data locations and custom commands remain respected.
