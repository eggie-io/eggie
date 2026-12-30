# Desktop events

The desktop app sends a few anonymous events to the Eggie service so we can see where installs and
first sign-ins fail. They go to `POST https://app.eggie.io/api/v1/desktop-events`, one per request,
and only from the installed app. A source run sends nothing unless `EGGIE_EVENTS_URL` is set.

## What is sent

- An event name and a few properties (below).
- A random `session_id`, new on every launch and kept only in memory.
- The app version, OS (`windows` or `macos`), OS version and CPU architecture.

## What is never sent

- No name, email, account, IP address, cookie or machine id. The service does not store the IP.
- No file paths or user names: error messages and setup failure reasons are cleaned first (home
  folder, user name, computer name, emails and other absolute paths are replaced) and cut to 200
  characters.
- Nothing from your projects, and nothing is written to disk besides a flag that the first launch
  was reported.

## Events

| Event | Properties |
|---|---|
| `app_first_launch` | none |
| `app_launch` | `background`: launched hidden at login |
| `env_setup_started` | none |
| `env_setup_step_failed` | `step`, `error_code`, `reason` (below); `wsl_update_attempts` (below) |
| `env_setup_succeeded` | `duration_sec`; `wsl_update_attempts` (below) |
| `signup_screen_shown` | none (sent by the VM on behalf of the console) |
| `signup_started` | `method`: `new` or `existing` (same) |
| `signup_completed` | `method`: `new` or `existing`; the app's sign-in was approved |
| `place_chosen` | `place`: `cloud` or `computer`, pressed on "Where should your projects live?" |
| `app_error` | `error_code` prefixed with the job (`connect`, `vm`, `recover`, `repair`, `runtime_update`, `uninstall`, `app_update`; `install` only for a failure outside any setup step), a cleaned `message`, and `where` (below) |

`reason` is the cleaned message the setup log shows for the failed step. A long one keeps its
first 60 characters and its end, 200 in all; so does `message`. When Windows could not turn on a
feature, `reason` holds the function and code Windows logged, not the sentence.

`where` is the place in the app's code that raised the error, as
`<module>.<function>:<line>` (for example `host.core.install.run_install:210`):
the deepest frame in Eggie's own code, otherwise the deepest frame at all. It names modules,
never files, so it holds no path from your computer. It is left out when the error has no
traceback.

`wsl_update_attempts` (Windows, 1–3) is how many tries `wsl --update` took; it is sent only when
the update ran in that setup run. Setup retries it twice on its own, behind one permission prompt.

`step` is one of `preflight`, `install_runtime` (macOS), `remediate`, `reboot_gate` (Windows),
`fetch_image` (Windows), `create_vm`, `ssh_alias` (macOS), `bootstrap`, `connect`, `verify`,
`finish`.

## Error codes

`error_code` is `<code>`, or `<code>:<hresult>` when a Windows/WSL HRESULT such as `0x8007274c` is
in the error. A failure not in the table sends the exception class name (`OSError`), meaning "not
catalogued yet".

| Code | Step(s) | What happened |
|---|---|---|
| `windows_build_too_old` | preflight | Windows is older than build 19045; the user must run Windows Update. |
| `cpu_virtualization_off` | preflight | CPU virtualization (VT-x / AMD-V) is turned off in the BIOS/UEFI. |
| `low_disk_space` | preflight | Less than 10 GB free disk space. |
| `macos_too_old` | preflight | macOS older than 13. |
| `elevation_declined` | remediate, create_vm | The user dismissed the Windows administrator prompt (turning on WSL features, or forwarding a port). |
| `wsl_features_failed` | remediate | `wsl --install --no-distribution` (turning on Virtual Machine Platform / WSL) failed. |
| `wsl_features_still_off` | remediate | Turning the features on succeeded and Windows restarted, but Virtual Machine Platform is still off. |
| `wsl_update_failed` | remediate | `wsl --update` (installing Store WSL) failed after up to three tries, or could not be run. |
| `download_failed` | fetch_image, install_runtime | The Ubuntu image or the Lima download could not be fetched (network). |
| `checksum_mismatch` | fetch_image, install_runtime | A download finished but its SHA-256 did not match. |
| `lima_unsupported_cpu` | install_runtime | No Lima build for this Mac's processor. |
| `lima_archive_invalid` | install_runtime | The Lima download is missing `limactl` or holds an unsafe path. |
| `lima_not_runnable` | install_runtime | The downloaded `limactl` failed to run. |
| `lima_wrong_version` | install_runtime | The downloaded `limactl` reports another version than the app expects. |
| `rootfs_missing` | create_vm | The downloaded Ubuntu image is not on disk when the VM is created. |
| `vm_import_failed` | create_vm | `wsl --import` refused to create the VM. |
| `vm_create_failed` | create_vm | `limactl start` could not create the VM. |
| `vm_configure_failed` | create_vm | Writing the VM's first boot settings (`/etc/wsl.conf`) failed. |
| `vm_start_failed` | create_vm, bootstrap | The VM exists but would not start (or restart). |
| `vm_stop_failed` | bootstrap | The VM would not stop for its first restart. |
| `vm_unresponsive` | any | The VM exists but does not answer (the WSL service hang, usually with `:0x8007274c`). |
| `port_forward_failed` | create_vm | A host port could not be forwarded into the VM (often another program holds it). |
| `ssh_setup_failed` | ssh_alias | Lima's SSH details or the VM's host keys could not be read, or `~/.ssh` could not be written. |
| `bootstrap_failed` | bootstrap | The Eggie installer inside the VM exited with an error (apt, Docker, image pull, skills). |
| `bootstrap_no_network` | bootstrap | The Eggie installer failed and the VM could not reach one or more sites it downloads from (DNS, VPN, proxy, antivirus); the log names them. |
| `bootstrap_incomplete` | bootstrap | The installer reported success but did not finish (no runtime marker). |
| `bootstrap_bad_source` | bootstrap | The runtime URL or ref holds characters the VM command line cannot carry (dev overrides only). |
| `api_unreachable` | connect, verify | The Eggie service inside the VM did not answer in time. |
| `api_incompatible` | connect | The service inside the VM speaks an API version this app does not, and updating it did not help. |
| `api_not_accepted` | connect | The service that answered refused this computer's token, even after a reinstall: most likely another account's Eggie holds the port. |
| `api_error` | connect, verify | The service inside the VM answered with an error not listed above. |
| `verify_no_answer` | verify | The test project never answered on its address. |
| `verify_http_error` | verify | The test project answered, but not with HTTP 200. |
| `verify_not_running` | verify | The test project's containers did not stay running, or did not start. |
| `verify_no_address` | verify | The test project started but exposed no HTTP address. |
| `verify_cleanup_failed` | verify | The test project worked but could not be removed afterwards. |
| `job_timeout` | verify | A job in the VM (starting the test project) took too long. |
| `job_failed` | verify | A job in the VM (starting the test project) failed. |
| `vm_remove_failed` | — (`uninstall/`) | The VM could not be deleted (`wsl --unregister`, `limactl delete`). |
| `wsl_restart_failed` | — (`recover/`) | `wsl --shutdown` failed while recovering a VM that stopped answering. |
| `vm_running` | — (`uninstall/`) | Uninstall was asked for while the VM was still running. |
| `webview_unavailable` | — (`app_error`) | The window could not open (on Windows usually the missing WebView2 runtime). |
| `uncaught` | — (`app_error`) | An exception nothing caught; `message` says which. |
| `bridge_reply_lost` | — (`app_error`) | The window loaded a new page before a call's answer arrived; harmless. `message` is the function name. |
| `local_name_unresolved` | — (`app_error`) | Setup worked, but this computer cannot find `*.local.eggie.space` (a router, VPN or DNS filter refuses it), so projects open at `.localhost` instead. Sent once per setup. `message` says what the lookup answered. |

## Error reports

When something goes wrong, the app shows a Send report button beside Copy log. Nothing is sent until you press it, and you see the exact text first. The events above do not change: a report is separate from them.

- **What it holds.** The text shown on that screen and the last lines of the app's log, cleaned of your user name, computer name, folders and email addresses. With it go the app version, OS, OS version and CPU architecture, and for a failed setup the step and its error code. Nothing from your projects.
- **Not linked to anything.** A report carries no `session_id`, account, cookie or machine id, so it is not linked to the anonymous events, to other reports or to the website visitor.
- **Your email, only if you tick the box.** "Share my email so Eggie can contact me about this" is off by default. Ticked, the report carries your account email when you are signed in, or the one you type when you are not. Unticked, no email leaves the computer.
- **What the email is for.** Only to reply about that report. It is not added to your account, a mailing list or analytics. A reply is ordinary support email, kept as the [privacy policy](https://eggie.io/privacy) says for messages to us.
- **When it is removed.** Reports are deleted after 90 days, together with their email. The team's notice about a new report holds neither the log nor the email.
- **No IP address** is stored with a report.
