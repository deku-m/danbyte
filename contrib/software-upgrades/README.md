# Software upgrade playbooks

Example Ansible playbooks for [software upgrades](../../docs/features/software-upgrades.md) from Danbyte. One job
upgrades one device to the image Danbyte sends.

| `upgrade_with` | For | Collection |
|---|---|---|
| `iosxe` | Cisco IOS XE in install mode, 16.6 and later | `cisco.ios` |
| `nxos` | Cisco NX-OS on Nexus 3000 and 9000 | `cisco.nxos` |
| `eos` | Arista EOS with one supervisor | `arista.eos` |
| `junos` | Juniper Junos | `juniper.device`, and `junos-eznc` for Python |

**These are examples. They restart the device.** Nobody has run them on every model. Read the one you use, change it to your
own way of working, and try it on a test device first.

## What they do

1. Refuse a device, file name, address or checksum that isn't what it should be, and a job that begins too late. They look at
   the time again just before the install.
2. Stop when the device has another serial number than in Danbyte. Without one in Danbyte this is skipped.
3. Stop when the device already runs the version, or has too little space. For Junos the install itself looks at the space.
4. Have the device fetch the image from its **Source URL**, unless it is there already. For Junos the runner fetches it.
5. Compare the checksum. A wrong one stops here, before anything is installed.
6. Save the config in a file on the device, with the name Danbyte sends. When that fails, nothing is installed.
7. Save the config, install, and restart.
8. Wait until the device is back and reports the new version.
9. Only when it goes back to its old version: replace the config by the file from step 6 of the first upgrade, with the
   device's own command for that. What was changed after the upgrade is lost. NX-OS can do this from 7.0(3)I5(1).

The file from step 6 has the whole config, with its secrets, and stays on the device. Remove old ones yourself.

When Danbyte sends `upgrade_copy` in place of `upgrade`, they stop after step 5: the image is copied before the maintenance.
Not for Junos, where the image goes to the device with the install.

When Danbyte sends `upgrade_check`, they only look and change nothing: whether they can sign in, whether the image fits, and
whether its server has it. On IOS XE also whether the device is in install mode. They print a line such as
`danbyte-ready: ok The image is on it already` for each.

They print a line such as `danbyte-step: install` at each step, which Danbyte shows as the progress of the device.

When the platform has checks of your own in Danbyte, they run those commands before the install and again after it, and print a
line such as `danbyte-check: 1 after ok 4 lines` for each. One that isn't good before stops here, before anything is installed.
They refuse a command that doesn't begin with `show`, `display`, `get`, `dir` or `info`.

Danbyte then looks at it from the outside: monitoring, ports and neighbours.

## In AWX

1. Copy this folder to a Git repository of your own, and add that as a project.
2. Make an inventory with only the host `localhost`, with the variable `ansible_connection: local`.
3. Make a job template with `upgrade.yml`, that inventory, and a Machine credential for the devices. Turn on **Prompt on
   launch** for the variables, and **Concurrent jobs**.
4. In Danbyte, add an automation target for it, tick **Use for software upgrades**, and set the extra variables to
   `{"upgrade_with": "iosxe"}`. Use one target per kind of device.

Three more extra variables: `upgrade_any_serial`, with any value, skips the serial number, for example for a Juniper Virtual
Chassis that reports the one of another member. `upgrade_disk` is `bootflash:` on most IOS XE routers, and `upgrade_vrf` is the VRF in which a
Nexus fetches the image, `management` by default.

Give the image a **File name**, a **Checksum** (MD5 or SHA-512) and a **Source URL** without a password in it, or attach the file in
Danbyte: then the device fetches it there, with a link that ends by itself.

## By hand

```bash
ansible-galaxy collection install -r requirements.yml
ansible-playbook upgrade.yml -u admin -k -e upgrade_with=iosxe -e @example.json
```

`example.json` has what Danbyte sends.

Ansible runs what is between `{{` and `}}` in variables from `-e`. Danbyte sends no upgrade with that in the name of a
device or an image. The other fields of the message, such as `devices`, are not checked: give your playbook only
`upgrade` and your own variables.
