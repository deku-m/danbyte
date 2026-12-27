---
icon: lucide/file-down
---

# Software images and targets

Keep a list of the software versions you use, with their file, checksum and whether they may still be used. And say which
version each device should run, also when that isn't the same everywhere.

Danbyte only writes this down. It doesn't download a file, and it changes nothing on a device. To bring devices to a version with your own automation, see [Software upgrades](software-upgrades.md).

## Add an image {#images}

1. Open **Software & lifecycle → Software images** and press **Add image**.
2. Choose the **Platform** and enter the **Version**, the way devices report it: `17.9.5`, not `17.09.05`.
3. Choose a **Status**.
4. Fill in what you know of the file, and save.

| Status | Use it for |
|---|---|
| *Recommended* | The version you want people to choose |
| *Allowed* | Fine to use. New images have this |
| *Deprecated* | Still works, but on its way out |
| *Blocked* | Must not be used. It can't be chosen as a target |

| Field | |
|---|---|
| **Device types** | Only for these. Empty means every device type of the platform |
| **Checksum** | MD5, SHA-1, SHA-256, SHA-384 or SHA-512. Danbyte sees which one it is. Needed for a [software upgrade](software-upgrades.md) |
| **Where it is kept** | The address in your own file store: `http`, `https`, `scp`, `sftp`, `ftp` or `tftp`. Without a password, because everybody who may see the image can read it |

If a version comes as several files, add an image for each. The list shows how many devices and VMs run the version. Click
the number to see them. You only count what you may see.

Tick several images to change their status with **Edit**.

## Say which version a device should run {#targets}

The **Target version** of a platform is for everything on it. For exceptions, add a target:

1. Open the platform, its **Software** tab, and press **Add target**.
2. Enter the version. The versions of your images are suggested.
3. Choose a **Site**, a **Role**, a **Device type**, or more than one. All that you choose must fit.

When several targets fit a device, one for its site counts first, then one for its role, then one for its device type.
If none fits, the platform's own version counts.

!!! example
    IOS XE has target `17.9.5`. You add `17.12.4` for the role *Core*, and `17.6.8` for the site *Oslo*. A core switch in
    Oslo should then run `17.6.8`. To have `17.12.4` there too, add a target for *Oslo* and *Core* together.

A VM has no device type, so a target with a device type is never for a VM.

You can't choose a version when all its images are blocked, or when none of them is for the device type. A version without
an image is fine. If you block an image later, the targets that use it stay, so change those yourself.

## See what is off target {#off-target}

The device's page shows both, such as *17.9.4a · target 17.9.5*. Hold the mouse on it to see what the target was set for.
The lists of devices and VMs have the columns **Software version** and **Target** and the filter **Software target**, and
[compliance](compliance.md) has a check for it. See [Software target](lifecycle.md#software-target).

## Permissions {#permissions}

| To | You need |
|---|---|
| See, make, change, delete images | *view*, *add*, *change*, *delete* on software images |
| The same for targets | *view*, *add*, *change*, *delete* on software targets |

A permission for some sites only covers the targets that name one of those sites. The roles made for a site don't include
targets, so give that right yourself if a site chooses its own versions. The target of a device shows to everybody who may see
the device.

The calls are on [Lifecycle and SBOM](../reference/api/lifecycle.md#software-images).
