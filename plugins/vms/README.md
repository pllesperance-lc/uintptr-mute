# VMs plugin

The virtual machines of a Google Cloud project as a page in mute, and those a program of yours adds (VMs on your Macs, say):
- a table grouped by Google Cloud and by Mac, with the OS as Platform, Arch and Version ("Windows Server 2025" on x86_64 is Windows / x86_64 / Server 2025);
- who each VM is for, in its Owner column (below);
- a one-hour CPU and memory graph per VM, from Cloud Monitoring, a few minutes late;
- the cost since each VM started, and per hour;
- what your own program knows of them: graphs of now, a process's CPU and memory (the Sensor column), notes.

Click a VM for its machine type, address (with a copy-able `ssh` line), disks, labels, larger graphs and full notes.

## Owner

The Owner column says whose each VM is, the first of:
- a Google Cloud VM's `owner` label. One that ends with four hex digits (`maxime-b183`, a session's) shows the person, `maxime`; its tooltip and the VM's details have the whole label;
- the owner your own program gives;
- for a Google Cloud VM without the label (one made by hand), the account that created it: the `compute.instances.insert` entry of the project's Admin Activity audit log, which Google keeps 400 days. The column shows the part before the `@`.

The audit log is not asked for a VM with the label. It is asked once per VM, on a thread of its own: a search that finds nothing reads all 400 days, about 20 s. A failure is asked again 10 minutes later, and the VM's details say why (reading the audit log needs `roles/logging.viewer` on the project).

## Cost

An estimate from Google's list prices (the Cloud Billing catalog, kept a week in `state/`): the machine, its GPUs, its disks, and Windows. It leaves out discounts, traffic and snapshots. A `+` after a price says that a part of the VM is not in it. A stopped VM still pays for its disks.

## The table

Click a column's heading to sort the VMs of each group by it: names and versions A to Z, numbers biggest first. Click again to reverse; a third click goes back to the names' order. Drag a heading's right edge to make its column wider or narrower (what no longer fits is cut short); double-click the edge to let the column fit its contents again. mute's server keeps the sort and the widths, so every browser shows the same.

Drag the bottom edge of any row to make every row taller or shorter. The graphs grow with the rows, and get their time axis once there is room. mute's server keeps the height; double-click the edge to go back to the default.

The plugin adds:
- a button with a server icon to the activity bar, under the Explorer. The button opens the table, which takes the whole width: the side panel steps aside. Another activity button (or Alt ⇧ F) brings that side panel back next to the table, and the VMs button takes it away again;
- `g v`;
- VMs in the phone's bottom bar, where the VMs are cards.

## Turning it on

It needs `gcloud`, logged in (`gcloud auth login`). Add a `[plugins.vms]` table to `~/.config/mute/config.toml`, then restart mute. Without the table, mute has no VMs view and asks Google nothing.

```toml
[plugins.vms]
project = "my-project"        # Google Cloud project (default: gcloud's own)
interval = 10                 # seconds between polls
all = false                   # also stopped and suspended VMs, which still pay for their disks
gcp = true                    # false: only what `extra` has
extra = ""                    # a program that adds to the VMs (below): its command
ssh_keys = ""                 # which public keys are yours, for the user in a VM's ssh line (default: ~/.ssh/*.pub)
account = ""                  # gcloud account to use (default: gcloud's active one)
credentials = ""              # a service account key file for gcloud, instead of the account
quota_project = ""            # project the price catalog's API quota is charged to
gcloud = ""                   # the gcloud program (default: found on PATH, or in Homebrew's and the SDK's usual places)
idle_minutes = 5              # stop polling this long after the last page looked
```

`enabled = false` turns it off and keeps the settings. `path = "…"` loads the plugin from another folder.

An unknown setting keeps the plugin from loading. mute starts anyway, and the bell says why. `vmtop`, `ssh`, `utm` and `utm_configs`, from when the plugin ran another program, `vmtop.py`, are still accepted and do nothing: what they showed is for `extra` now.

What it reads takes `roles/compute.viewer` and `roles/monitoring.viewer` on the project, and `roles/logging.viewer` for who created a VM. It only reads.

## A program of your own: `extra`

`extra` is a command: a program and its arguments, `~` allowed. A `.py` file runs with mute's own Python. It has the environment `gcloud` needs for the same account or credentials, and `gcloud` on its `PATH`. mute runs it as long as it polls, and talks to it in lines of JSON. What it prints on stderr goes to mute's log.

At each poll it reads one line, the project's VMs:

```json
{"project": "my-project", "interval": 10.0, "once": false,
 "vms": [{"id": "123", "name": "web", "zone": "us-central1-f", "running": true, "started": 1798496148.1, "labels": {"owner": "sam"}}]}
```

It writes a line whenever it has something new, which replaces the one before. Everything is optional:

```json
{"macs": [{"label": "studio", "note": "", "asked": 1798496148.1}],
 "vms": [{"name": "sonoma", "mac": "studio", "owner": "sam", "started": 1798490000, "platform": "macOS", "os": "macOS 14",
          "arch": "arm64", "cpus": 4, "memory_gib": 8, "cpu": [[1798496100, 0.2]], "mem": [[1798496100, 0.5]]}],
 "about": {"123": {"live": true, "cpu": [[1798496100, 0.1]], "mem": [[1798496100, 0.3]], "notes": "disk 4% free"}},
 "notes": [], "footnotes": []}
```

- `macs`: the Macs, each with its `note` when it does not answer ("" when it does), and when it last did (`asked`).
- `vms`: VMs of its own, under their `mac`. `status` is `RUNNING` unless it says otherwise (`TERMINATED`, `SUSPENDED`: shown with `all` only).
- `about`: what it knows of a Google Cloud VM, by its id, instead of what Google says: `cpu`, `mem`, `live` (its graphs are of now), `sensor_cpu`, `sensor_rss`, `pressure`, `notes`. VMs of its own can have all of these too.
- `notes` are shown above the table, `footnotes` below it.

Graphs are `[[epoch seconds, value], …]`, oldest first: a fraction of the VM for `cpu` and `mem`, cores for `sensor_cpu`. `sensor_rss` is in bytes.

The end of its input is when to clean up and stop, within 6 s. With `"once": true` (`feed.py --once`), the input ends after one line, which it must answer in full before it exits, within a minute. If it dies, the page says so and shows Google's VMs alone; it is started again 30 s later.

`../../tests/fake/vms_extra.py` is an example.

## How it runs

`plugin.py` runs `feed.py` only while a page shows the VMs. The page asks `GET /api/plugins/vms` every 5 s, and that asking keeps it going. The feed stops `idle_minutes` after the last ask: nobody needs a poll every 10 s for a view nobody has open.

`feed.py` prints one JSON line per poll. It asks Google's REST APIs with `gcloud`'s access token, so a poll does not pay for a `gcloud` start:
- the VMs at each poll, their disks and graphs once a minute;
- the price catalog once a week, 30,000 prices in about 10 s, during which the VMs show without a cost.

A poll that fails keeps the VMs of the one before, with a note that says why.

`account` becomes `CLOUDSDK_CORE_ACCOUNT` for gcloud and `credentials` becomes `CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE`; the other settings become the feed's options.

## Files

- `plugin.py`: the server's part (the feed's life, `GET /api/plugins/vms`).
- `feed.py`: the polls, the extra program, one JSON line each. `--once` prints one poll and exits, for trying it by hand:
  ```sh
  python3 plugins/vms/feed.py -p my-project --once
  ```
- `gce.py`: what Google Cloud says of a project's VMs: what they run, their graphs, prices, who created them.
- `static/plugin.js`, `static/plugin.css`: the page's part.
- `../../tests/vms_test.py` tests the feed, `../../tests/vms_ui.py` the page, on `../../tests/fake/google.py`, `../../tests/fake/bin/gcloud` and `../../tests/fake/vms_extra.py`: made-up VMs, and nothing reaches Google.
