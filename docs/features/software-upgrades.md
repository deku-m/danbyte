---
icon: lucide/circle-arrow-up
---

# Software upgrades

Bring devices to another software version, a few at a time. Danbyte plans it, asks for approval, starts each device in turn,
checks it before and after, and stops when too many fail. The upgrade itself is done by your own [automation](automation-targets.md): an AWX job, a
webhook or a script. Danbyte doesn't sign in to the device.

This is off until an administrator turns on **Software upgrades** under **Settings → Integrations**.

## Before the first one {#prepare}

1. Add the version as a [software image](software-images.md#images), with its file name, checksum, and the file itself or where it is kept. An
   image without a checksum can't be installed.
2. Make a job in AWX, a webhook or a script that upgrades **one** device. It gets the device and the image, see
   [What your job gets](#payload).
3. Add it as an [automation target](automation-targets.md), and tick **Use for software upgrades**. Only a job that installs
   the image Danbyte sends should have this.

=== "AWX"

    In the job template, turn on **Prompt on launch** for the variables. Without it the job never hears which image to
    install, so Danbyte refuses to start it. Turn on **Concurrent jobs** too, or the devices of a batch wait for each other.
    Danbyte asks AWX every minute how the job went.

=== "Webhook"

    Give the target a secret, and let your program
    [report back](automation-targets.md#reporting-the-outcome-from-a-webhook-runner) when the device is done.
    A target that still [accepts the old signature](automation-targets.md#new-signature) can't be used for upgrades.

=== "Script"

    The device is a success when the [script](scripts.md#as-a-deploy-target) ends without an error.

There are [example playbooks](#playbooks) to start from.

!!! warning
    Try your job on a test device first.

## Plan an upgrade {#plan}

1. Open **Software & lifecycle → Software upgrades** and press **Plan upgrade**. The button is also on a software image and
   on the **Software** tab of a platform.
2. Choose the **Platform**, the **Version** and the **Automation target**.
3. Tick the devices. **Select the … that should run it** ticks the ones that have this version as their
   [target](software-images.md#targets) and don't run it yet. The column **Why not** says why a device can't be ticked.
4. Say how it should go, and save.

| Field | |
|---|---|
| **Start at** | No device starts before this date and time, in your own time zone. See [Schedule it](#schedule) |
| **Maintenance** | Devices start only while this [maintenance](maintenance.md) is on, and has a status that mutes alerts, such as *Confirmed*. A repeating one works too: the rest continues the next time. A device that is busy when it ends still finishes |
| **Copy the image ahead** | See [Copy the image ahead](#copy-ahead) |
| **Devices that go first** | They go alone. When one of them fails, the upgrade stops. With 0 there is no first batch |
| **Wait for me after the first** | The rest starts when somebody presses **Continue** |
| **Devices at the same time after that** | The next batch starts when all of the one before are done |
| **Never two redundant devices at the same time** | See [Redundant devices](#pairs) |
| **Stop after failed devices** | No more devices start once so many failed |
| **Minutes per device** | Without a result by then, the device counts as failed |
| **Back up the config before the install** | See [Back up the config](#backup). Only with Oxidized |
| **Check each device before and after** | See [below](#checks) |
| **Minutes to be as it was** | How long a device may take for that, once your job is done |
| **Days before it starts**, **Have the automation look too** | See [Check readiness](#ready) |
| **Channels** | Hear of it too, see [Messages](#messages) |

Under **Backed up by** you see which devices back it up, once Danbyte knows of any.

A device can be in one unfinished upgrade at a time. A stack is upgraded through its master, so its other members can't be
ticked. An upgrade has at most 500 devices.

## Redundant devices {#pairs}

With **Never two redundant devices at the same time**, on by default, a device waits while one that backs it up is being
upgraded, in this upgrade or in another one. It goes for every vendor, because Danbyte takes it from what you already keep. Two devices back
each other up when:

- they are in the same [VRRP, HSRP, GLBP or CARP group](../ipam/nat.md#fhrp-groups);
- they are *peers* in the [dependencies](../dcim/dependencies.md), or something depends on both with the same redundancy
  group;
- they are in the same redundancy group of an [SLA](sla.md);
- the ports of one LAG on another device are [cabled](../dcim/cabling.md) to both, such as with vPC or MLAG.

A stack counts as one device. An anycast gateway makes no pair, because every leaf has it. If Danbyte knows none of
these, it can't tell that two devices belong together: add them as *peers*.

Nothing is installed on a device, and it counts as failed, when one that backs it up:

- failed in the same upgrade and didn't go back. **Retry failed** does both again, one after the other;
- doesn't answer, as far as Danbyte monitors it. One that was just upgraded gets **Minutes to be as it was** to answer again.

[Going back](#go-back) only waits its turn. It isn't refused, because it is meant for when things are broken.

## Check readiness {#ready}

Press **Check readiness** on the page of an upgrade to hear days ahead what would go wrong. Nothing is installed, copied or
changed, so it needs no approval. Look under **Readiness** for the result, and press the badge for what was found.

| Danbyte looks whether | *Not ready* when |
|---|---|
| The device can go to the version | It has no usable image, or is in another upgrade |
| It has a primary IP address | It has none |
| It answers | All that monitors it says that it is down. Without monitoring too, when the device is checked before and after |
| What [backs it up](#pairs) answers | One of those is down |
| The image is on its server | The server says that there is no such file, or it has another size. When Danbyte can't reach the server that is only mentioned |
| Oxidized has its config | It hasn't, and the upgrade makes a [backup](#backup) |
| It can [go back](#go-back) | Never, this is only mentioned |

Tick **Have the automation look too** to have your own job sign in and look at what Danbyte can't see, such as the free space. Do
that only when it knows how to [only look](#payload). The example playbooks do.

**Days before it starts** does all this by itself, that many days before the start time or the maintenance. The upgrade must be
*Scheduled* by then. Who works on it gets a [message](#messages) when a device isn't ready. With 0 it is only done when
somebody presses the button.

The check never holds an upgrade up. What it found can be old by then, so the checks at the start are done all the same.

## Approve and start {#approve}

Somebody with the right to *approve* software upgrades presses **Approve**. That can be who made it. They must be allowed to
see all its devices. If two people must always look, give *approve* only to people who can't *add* or *change* upgrades. A change
after that needs a new approval, and so does another file, checksum, address or device type on its software image. An upgrade
that already started pauses then. To do without the step, turn on **Upgrades without approval** under
**Settings → Integrations**.

Then press **Start**. Before each batch, Danbyte checks again that the integration, the target and the person who pressed
Start are still allowed to do this, that the image isn't blocked, and that the device doesn't run the version already.

### How long an approval counts {#approval-end}

An approval counts for 30 days. To change that, fill in **An approval counts for** at **Upgrades without approval** under
**Settings → Integrations**, up to 365 days. With `0` it has no end. A change is for the approvals that come after it.

The days begin at the approval, or at **Start at** when that is later. They begin once more when the first device starts, so an
upgrade that waited long for its maintenance isn't stopped halfway. The page of the upgrade shows **Approved until**.

After that, somebody must approve it again before a person starts it, continues it or retries a device, and whoever can approve
gets one [message](#messages). An upgrade that is *Scheduled* or *Running* goes on.

## Schedule it {#schedule}

Fill in **Start at** and have the upgrade approved. Then press **Schedule**: it becomes *Scheduled*, and starts by itself
within a minute of that time. You don't have to be there.

If Danbyte itself was down at that time, it still starts when it is back within an hour. After that it pauses and tells you,
so that nothing restarts while people work. With a maintenance, that decides until when.

It never starts when nobody pressed **Schedule**. If the time passes while it still waits for that or for approval, whoever
works on it gets a [message](#messages). It then starts as soon as somebody presses **Start**.

With a [maintenance](maintenance.md) too, a device needs both: the time has passed and the maintenance is on. Without one,
nothing mutes the alerts of the devices that restart. **Wait for me after the first** also counts for a scheduled upgrade: the rest waits
until somebody presses **Continue**. Turn it off if the whole upgrade must run on its own.

To choose another time once it is scheduled, cancel it and plan a new one.

## Copy the image ahead {#copy-ahead}

Copying an image can take longer than installing it. With **Copy the image ahead**, Danbyte has your job copy the image
to the devices as soon as somebody presses **Schedule** or **Start**, while the upgrade waits for its start time or its
maintenance. It does as many at the same time as in a batch. Nothing is installed and no device restarts before that.

Under **Progress** a device says *Copying the image*, *Image copied* or *Not copied yet*. Press it for the log. A copy that
fails holds nothing up: the upgrade copies the image itself then. You get a [message](#messages) when it happens. To try it
again before it starts, press **Pause** and then **Continue**.

When the device is upgraded, your job checks the file again, so a file that was changed or removed is copied once more. A
device whose copy is still busy waits for that.

Your job must know how to [only copy](#payload). The example playbooks do for Cisco IOS XE, NX-OS and Arista EOS. For Junos
the image goes to the device with the install, so there is nothing to copy ahead.

!!! note
    Copying uses the network and the device while people work. The devices need room for the image.

## Back up the config {#backup}

With **Back up the config before the install**, Danbyte asks [Oxidized](oxidized.md) for a new backup of each device when its
turn comes, and waits until it is there. That often adds a minute or two per batch. Then it looks at the device and has your job install.

When there is no new backup within 15 minutes, nothing is installed on that device and it counts as failed. The page says what
Oxidized answered. **Retry failed** tries again.

Oxidized must be turned on and have every device in the upgrade, or you can't save it. The backup stays in Oxidized: you find
it on the device, under **Config → Config backup → History**. [Going back](#go-back) doesn't
use it, but the copy that your job saves on the device itself.

## Messages {#messages}

You don't have to keep the page open. Danbyte tells people with the bell and an email:

| When | Who |
|---|---|
| It waits for approval, also again after a change | Who can approve it. If nobody has that right, the superusers |
| An image couldn't be [copied ahead](#copy-ahead) | Who made, changed or started it |
| A device isn't [ready](#ready), when Danbyte looked by itself | The same |
| Its start time passed and nobody started it | The same |
| It is approved | Who made, changed or started it |
| It pauses by itself: after the first devices, after a failure, or when something is no longer allowed | The same |
| All devices are done | The same |

Nobody hears of what they did themselves, or that somebody paused or cancelled it. Turn off the emails under
[**Preferences → Profile → Task emails**](../reference/app-settings.md#prefs-task-emails).

Under **Channels** you choose [notification channels](../monitoring/notifications.md) that hear all of this too, such as Slack or Teams.
PagerDuty only hears that it paused, failed or succeeded.

## Checks before and after {#checks}

Danbyte looks at each device itself, from the outside. It uses what [monitoring](monitoring.md) and
[SNMP](snmp-discovery.md) know, and has both read the device again at that moment.

**Before**, Danbyte needs a new reading. A device that doesn't answer is left alone: nothing is installed, and it counts as failed.
So does one that gives no new result within 5 minutes, doesn't answer SNMP while Danbyte has a login for it, or isn't monitored
at all while its platform has no [checks of your own](#own-checks). To upgrade devices that Danbyte doesn't monitor, turn off **Check each device before and after**.

**After** your job says it is done, the device must be as it was within **Minutes to be as it was**:

| | Fails when |
|---|---|
| *Version* | It reports another version than the one of the upgrade |
| *Monitoring* | A check that was up isn't |
| *Cabled ports* | A port with a [cable](../dcim/cabling.md) in Danbyte had a link and hasn't |
| *Neighbours* | A switch or access point that it saw over LLDP or CDP is gone |
| *BGP neighbours* | One that was established isn't |
| *OSPF neighbours* | One that was full or two-way is neither |
| *Other ports* | Never. Ports without a cable in Danbyte that lost their link are only mentioned |

Danbyte reads the BGP and OSPF neighbours over SNMP, only for an upgrade. Routing often needs some minutes more than the
device, so give a router more **Minutes to be as it was**. Not checked are:

- neighbours in another VRF than the default one, and OSPF or BGP that the device doesn't have in its SNMP;
- BGP over IPv6, other than on Cisco;
- devices that an [Outpost](../monitoring/outposts.md) reads;
- a device whose neighbours couldn't be read before the upgrade.

Press the badge under **Check** to see what was found. *Not checked* means that Danbyte could tell nothing of this device. That
doesn't make it fail.

After a failed check, **Retry failed** checks again without installing again, unless the device still reports another version.

!!! tip
    Let your job end when the device is back, not when it restarts. Danbyte can only see that it has a new start by its version.

### Your own checks {#own-checks}

Danbyte can't see everything from the outside. For the rest, give a platform commands of your own, which your automation runs
on each device right before the install and again after it:

1. Open the platform, its **Software** tab, and press **Add check** under **Upgrade checks**.
2. Enter a **Command** that only shows something.
3. Choose what its answer must be, and enter the **Text**. Capitals count.

| The answer | Good when | Example |
|---|---|---|
| *Contains the text* | The text is in it | `show redundancy states`, text `STANDBY HOT` |
| *Doesn't contain the text* | The text is not in it | `show environment all`, text `FAILED` |
| *Has at least as many lines as before* | It has no fewer lines than before the install | `show ip bgp summary | include Estab` |

- One that isn't good **before** means that nothing is installed on that device.
- One that isn't good **after** is looked at again until **Minutes to be as it was** are over. That time is for all of them
  together. Then the device fails. **Retry failed** has your automation look again, without installing, and lines are still
  compared with those from before the install.
- When your job says nothing of a check, that is only mentioned. It must [know how to do them](#own-lines). The example
  playbooks do.

A command must begin with `show`, `display`, `get`, `dir` or `info`, and after `|` only a filter can come, such as `include`,
`match` or `count`. A platform has at most 20 checks. They are part of **Check each device before and after**, so an upgrade
without that doesn't do them. Untick **Use it in upgrades** to skip one for now.
For Junos the example playbooks know `match`, `except`, `count` and `no-more`.

A [readiness check](#ready) by your automation tries them too, days ahead.

## Progress {#progress}

The bar at the top says how many devices are done. For each device, **Progress** shows the step it is at:

1. *Back up the config*, by Oxidized, if you chose that
2. *Check before*, by Danbyte
3. *Copy the image*. *Not needed* when the file was there already
4. *Compare the checksum*
5. *Save the config on the device*, to [go back](#go-back) to
6. *Install*
7. *Restart*
8. *Put the config back*, only when it goes back
9. *Check after*, by Danbyte

Press it for the steps with their times, the checksum, and the log of your job. The page looks again every five seconds. AWX is
asked every minute, so its steps can be that much behind.

Your job tells steps 3 to 8 itself, by [printing a line for each](#steps). The example playbooks do. Without those lines the
upgrade works the same, and the steps say *Not reported*.

### The checksum {#checksum}

Your job measures the checksum of the file it is going to install, and Danbyte compares that with the
software image. With another checksum the device is *Failed*, also when the job says it went well. *Not reported* means that your
job didn't say it, or measured another kind, such as MD5 where the image has SHA-512.

!!! warning
    Let your job stop by itself on a wrong checksum, as the example playbooks do. Danbyte hears of it afterwards and can't stop a
    job in AWX. A webhook runner is told: the answer to its report has `"status": "failed"`.

## While it runs {#run}

| Status | |
|---|---|
| *Waiting for approval*, *Ready* | Nothing started. You can still change it |
| *Scheduled* | It waits for its start time or the maintenance |
| *Running* | Devices are being upgraded |
| *Paused* | No more devices start. The page says why. **Continue** goes on |
| *Succeeded*, *Failed* | All devices are done. *Failed* means at least one failed |
| *Cancelled* | Ended for good |

- **Pause** and **Cancel upgrade** never stop a device that is busy. Stop that one in AWX.
- **Retry failed** does the failed devices again, before the ones that are left. The others aren't touched.
- **Continue** after a failure accepts it: the count of **Stop after failed devices** starts again.
- **Reports now** is the version Danbyte last read from the device, for example over SNMP. It follows after the next read, so
  it can be behind the result.
- While a device is *Checking before*, nothing is installed yet. **Pause** and **Cancel upgrade** stop it there.

- **AWX gave no clear answer** when Danbyte started the job, for example because it was slow. Danbyte then looks for the job in
  AWX before it says anything, and doesn't start a second one. The token in Danbyte must be allowed to see the jobs of the template.

!!! note
    A device that took too long is *Failed* here, but its job may still be going. **Retry failed** doesn't start a second one
    while AWX or the script is still busy with the last. After a webhook Danbyte can't know that, so look before you retry.

## Go back to the old version {#go-back}

When a device isn't well after its upgrade, press **Go back**. The button is there once no device is busy and the upgrade is
paused or over. You choose only the failed devices, or also the ones that succeeded.

Danbyte makes a new upgrade to the version each device came from. It needs an approval of its own: open it, press **Approve** and
then **Start**. If you may approve, you can do both yourself. With **Upgrades without approval** it starts right away. It doesn't
wait for a maintenance, so think of your alerts. After it, the device is compared with how it was *before the first upgrade*.

- The old version must be a [software image](software-images.md#images) too, with a checksum. **Can go back to** on the page
  says whether it is, so look at that before you start.
- A device on which Danbyte still reads the old version is left out, unless a person typed that version: Danbyte never changes a typed one, so it can be from before the upgrade. Left out too is one that went back already, or one that a later upgrade had: go back
  from that one.
- You can't delete the first upgrade while devices still go back from it.

### The config {#go-back-config}

**Also put the config from before the upgrade back** is on. Your job saves the config in a file on the device just before the
install. When the device goes back, it installs the old version first, and then replaces the config by that file. The version
that reads the config is then the one that wrote it. Danbyte never sees the config, only the name of the file.

- What was changed in the config after the upgrade is lost.
- A device without a saved config is left out, for example when its job doesn't [say that it saved it](#steps). Turn the option
  off to put only the version back.
- When your job doesn't say that it put the config back, the device is *Failed*. **Retry failed** tries that again.

!!! warning
    The config goes back once the device runs the old version and can be reached. If the old version drops the settings that
    you sign in with, you need the console. Try going back on a test device first.

## Keep a report {#report}

Once an upgrade has started, **PDF report…** on its page makes a [report](reports.md) to save, print or send. Tick what is in it:

| Section | What is on it |
|---|---|
| **The upgrade** | Who made, approved and started it, when, and the image with its checksum |
| **Devices** | The versions, the result, the checksum and the times of each device |
| **Checks after the install** | What Danbyte [saw](#checks) of each device |
| **Your own checks** | How [those](#own-checks) went, before and after |

As for every report you choose the paper, a [cover page](reports.md#cover-page) and a [sensitivity label](reports.md#sensitivity-label).
It holds only what you may see yourself. Devices that you may not see are only counted.

## What your job gets {#payload}

The usual [fields of a deploy](../reference/api/automation.md#deploy), with `event` set to `upgrade`, one device, and:

```json
{"upgrade": {
  "job_id": "<id>", "job": "Access switches to 17.9.5",
  "device": {"id": "<id>", "name": "sw-ams-01", "primary_ip": "10.0.0.11",
             "serial_number": "FOC0000A0AA", "platform": "ios-xe", "device_type": "C9300-48P", "site": "Amsterdam"},
  "from_version": "17.9.4a", "version": "17.9.5",
  "image": {"id": "<id>", "file_name": "cat9k_iosxe.17.09.05.SPA.bin",
            "size_bytes": 1234567890, "checksum": "…", "checksum_type": "sha512",
            "source_url": "https://files.example.com/cat9k.bin"},
  "config": {"save_as": "danbyte-0123456789ab-1.cfg", "restore": ""},
  "start_before": 1798434000}}
```

Compare `device.serial_number` with what the device says before you do anything: an address in Danbyte can be old, and belong to
another device by now. It is empty when Danbyte has none.

`start_before` is a time in seconds since 1970 (Unix time). Do nothing after it, and look at it again just before the install. It is the end of the maintenance, or the end of
**Minutes per device** when that comes first. An AWX job that still waits in AWX at that time is cancelled by Danbyte, when the
token may do that.

`config` has names of files on the device. Save the config as `save_as` before the install. When `restore` isn't empty, the
device goes back: replace its config by that file once the old version runs. Do that too when it runs the old version already.
AWX hands an empty text on as `null`, so write `restore | default('', true)` in a playbook of your own.

`source_url` is where the image is kept. When the [file is attached](software-images.md#file) and that field is empty, it is a link to Danbyte
that works without signing in, until some time after **Minutes per device**.

When the platform has [checks of your own](#own-checks), `upgrade` also has `checks`:

```json
{"checks": {"before": true, "minutes": 15, "list": [
  {"id": "1", "name": "BGP neighbours", "command": "show ip bgp summary | include Estab",
   "expect": "lines", "text": "", "lines": null}]}}
```

`expect` is `contains`, `lacks` or `lines`. `before` is whether to look before the install too, `minutes` is how long the device
may take after it, and `lines` is how many there were before an earlier try. The answers go back as [lines](#own-lines).

When a version has several images, the device gets one for its own device type before one for every type, and then the one
with the better status. In a playbook these are variables, such as `upgrade.image.file_name`. The host to work on is
`upgrade.device`.

Danbyte sends nothing when a name or address in `upgrade` has `{{`, `{%` or `{#` in it: Ansible would run that as code. The other
fields can have it, such as the description of a device, so don't use those with `ansible-playbook -e`. AWX doesn't run them.

To only [copy the image ahead](#copy-ahead), `event` is `upgrade_copy` and the same fields are in `upgrade_copy`, without `config`. There is no
`upgrade` then, so a job that doesn't know this can't install by mistake. It must copy the file, compare the checksum and
stop. It is a success when the right file is on the device.

To only [look whether the device is ready](#ready), `event` is `upgrade_check` and the same fields are in `upgrade_check`, without
`config`. There is no `upgrade` or `upgrade_copy` then. It must change nothing on the device, and print one line for each thing it
looked at. `ok` is good, `bad` makes the device *Not ready*, and `note` is only mentioned:

```text
danbyte-ready: ok 9.1 GB is free, 1.2 GB is needed
danbyte-ready: bad It is not in install mode
danbyte-ready: note The image server does not answer a ping from the device
```

Danbyte keeps the first 20 lines. A job that ends with an error makes the device *Not ready* too. It gets at most 15 minutes.

## Say how far it is {#steps}

Print one line when a step begins. Whatever is around it doesn't matter, so `ansible.builtin.debug` will do:

```text
danbyte-step: copy
danbyte-step: checksum 0123456789abcdef0123456789abcdef
danbyte-step: save
danbyte-step: save danbyte-0123456789ab-1.cfg
danbyte-step: install
danbyte-step: restart
danbyte-step: restore
```

Print `save` again once the config is in the file, with the name that Danbyte sent. `restore` is for a device that goes back.

Danbyte reads the output of the AWX job or the script. A webhook runner sends these lines in `log`, with
[`"status": "running"`](automation-targets.md#reporting-the-outcome-from-a-webhook-runner). Report the checksum once, after
copying, and measure it on the file itself: don't repeat the one Danbyte sent.

### Say how your own checks went {#own-lines}

For each of the [checks](#own-checks) in `checks`, print one line before the install and one after it, with its `id`, then `ok`,
`bad` or `unknown`, then what you saw:

```text
danbyte-check: 1 before ok 4 lines
danbyte-check: 1 after bad 3 lines
```

For `lines`, begin what you saw with the number: Danbyte keeps it for a retry. Stop when one is `bad` before the install. Use
`unknown` when the device didn't answer the command. In a readiness check, print `danbyte-ready:` lines instead.

## Example playbooks {#playbooks}

The folder [`contrib/software-upgrades`](https://github.com/danbyte-net/danbyte/tree/main/contrib/software-upgrades) of
Danbyte has Ansible playbooks that work with this, for Cisco IOS XE and NX-OS, Arista EOS and Juniper Junos. They check the serial number, the time, the free
space and the checksum, save the config, install, wait for the restart and look at the version. Its README says how to add
them to AWX. They can also only look whether a device is ready, and go back to an older version with its config, as far as the device allows that.

They are a start, not a product. Read the one for your devices and change it to how you work.

## Permissions

| To | You need |
|---|---|
| See upgrades | *view* on software upgrades. Devices you may not see are only counted |
| Plan one | *add* or *change* on software upgrades, and *change* on every device in it |
| Approve | *approve* on software upgrades, and *view* on every device in it |
| Start, continue, retry, go back, check readiness | *run* on software upgrades, *change* on every device still to do, and for a script the right to run it |
| Read the log of a device | *run* or *approve* on software upgrades, and for a script the right to see it |
| See the names of ports and checks in a result | *view* on every interface, or IP address, of that device |
| Save the report | *view* on software upgrades |
| Pause, cancel | *run* on software upgrades |
| See, make, change, delete [checks of your own](#own-checks) | *view*, *add*, *change*, *delete* on upgrade checks |

The calls are on [Automation API](../reference/api/automation.md#upgrades).
