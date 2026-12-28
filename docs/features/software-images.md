---
icon: lucide/file-down
---

# Software images and targets

Keep a list of the software versions you use, with their file, checksum and whether they may still be used. And say which
version each device should run, also when that isn't the same everywhere.

Danbyte only writes this down, and can [keep the file](#file) for you. It changes nothing on a device. To bring devices to a version with your own automation, see [Software upgrades](software-upgrades.md).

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
| **File on this computer** | See [Attach the file](#file) |
| **Device types** | Only for these. Empty means every device type of the platform |
| **Checksum** | MD5, SHA-1, SHA-256, SHA-384 or SHA-512. Danbyte sees which one it is. Needed for a [software upgrade](software-upgrades.md) |
| **Where it is kept** | The address in your own file store: `http`, `https`, `scp`, `sftp`, `ftp` or `tftp`. Without a password, because everybody who may see the image can read it |

If a version comes as several files, add an image for each. The list shows how many devices and VMs run the version. Click
the number to see them. You only count what you may see.

Tick several images to change their status with **Edit**.

## Attach the file {#file}

You need no file server of your own: Danbyte can keep the file.

1. Press **Browse…** under **File** and choose the image, for example in your *Downloads* folder. The file name is filled in.
2. Paste the **Checksum** from the site of the vendor. Danbyte refuses a file that has another one. Leave it empty and Danbyte
   measures the SHA-512 itself, but then nobody knows whether the file was damaged on its way to you.
3. Save. The bar shows how much was sent. Keep the page open until it is done.

On the page of the image, **Download** gives the file back. To take it away, edit the image, press the cross next to the file
and save. It also goes when you delete the image. A file has at most 8 GB, and Danbyte keeps 2 GB free on its disk.

In a [software upgrade](software-upgrades.md) each device gets a link to fetch it, which ends by itself: after the minutes per
device and one more hour. Whoever has the link can fetch that one file until then. For this:

- set the [address of Danbyte](../reference/app-settings.md#network-address) under **Settings → Network**, and let the devices reach it;
- with `https://`, the devices must trust the certificate of Danbyte.

When **Where it is kept** is filled in too, the devices fetch the file there. That is better for many devices at a far site: put
the file on a server close to them.

!!! note
    Attached files are not in the [backups](../getting-started/backup-restore.md) of Danbyte, because they are so large. A restore on
    the same server keeps them. On a new server, attach them again. Until then an upgrade says that the file is gone.

### Clean up old files {#clean-up}

The list of software images shows how much room the attached files take, and how much is free on the server. Press **Clean up
files…** to remove old ones. Those that nothing needs any more are ticked already. A file counts as needed when:

- an upgrade that isn't finished installs it. That one is never removed, also when you tick it;
- a device or VM runs its version, or it is a target version;
- the image is *Recommended*;
- devices came from it less than 30 days ago, and may go back to it;
- it was attached less than 30 days ago.

Only the file goes. The image stays with its checksum, and you can attach the file again. Danbyte removes nothing by itself.

### With an nginx of your own {#nginx}

With an nginx of your own, add this before its `/api/`. The site of the installer and the Docker image have it:

```nginx
location ~ ^/api/(software-images/[^/]+/file/$|software-files/) {
    access_log off;                    # the link of a device is in the address
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_request_buffering on;
    proxy_max_temp_file_size 10240m;
    proxy_read_timeout 600s;
    client_max_body_size 8g;
}
```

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
| Download the attached file | *view* on software images |
| Attach, remove or clean up files | *change* on software images |
| The same for targets | *view*, *add*, *change*, *delete* on software targets |

A permission for some sites only covers the targets that name one of those sites. The roles made for a site don't include
targets, so give that right yourself if a site chooses its own versions. The target of a device shows to everybody who may see
the device.

The calls are on [Lifecycle and SBOM](../reference/api/lifecycle.md#software-images).
