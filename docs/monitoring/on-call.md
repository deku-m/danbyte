---
icon: lucide/phone-call
---

# On-call

Plan who can be reached when something fails, and see who that is now. Find it under **Monitoring → On-call**.

Danbyte doesn't send alerts to the person on call. Alerts go to your [channels](notifications.md).

## Add a team {#add-a-team}

A team is a group in which one person at a time is on call. Make one for each phone you want answered, such as *Network* and *Servers*.

1. Open the **Teams** tab and press **New team**.
2. Fill in the **Name** and the **Time zone** of the team.
3. Under **If nobody is on call**, pick whom to contact when a shift is empty.
4. Under **Rotation**, add the people in the order of their turns. Leave it empty when you only plan single shifts.
5. Choose how long each turn lasts, the first day and the time of the handover. **Coming turns** shows what comes of it.
6. Save.

Pick a contact, such as the service desk of a supplier, or choose **People** for a user of Danbyte. A user gets a
[contact](../features/contacts.md#people-as-contacts) when they don't have one yet.

A handover at 08:00 stays at 08:00 when the clocks change.

### On-call hours {#hours}

With **Only on call at certain hours** nobody is on call at other times, and that doesn't count as an empty shift. A time before
the start is on the next day, so *18:00 to 08:00* is a night. A night belongs to the day it begins. A shift you plan by hand
counts outside the hours too.

## Plan a shift {#shifts}

Press **Add shift**, or select a bar in the calendar to cover for that person. A shift goes before the rotation. When somebody else
is on call at that time, it is a *cover* and goes before other shifts too. Of two covers, the one you planned last counts.

A shift that is over can't be changed.

## Time away {#time-away}

Press **Time away** and fill in who and which days. Their turns, in every team, go to the person under **Covered by**, or else to the
next person in the rotation who is there.

## Empty shifts {#empty-shifts}

Above the calendar are the times in the next 28 days when nobody is on call. **Fill it** plans a shift for that time. A shift is empty when:

- nothing is planned,
- everybody who could take the turn is away,
- the account of the person was deactivated or deleted. Their turns aren't given to somebody else by themselves.

## The badge {#the-badge}

**On-call** in the top bar is **Active** when at least one team has somebody on call. Select it for a short list with buttons to call and
mail. Turn it off, or hide it while nobody is on call, under **Settings → Monitoring → Alerts → On-call**.

## The past {#the-past}

Danbyte keeps who was on call. A new rotation, a changed shift or a deleted account changes what comes, never what was. Deleting a team
deletes its past too.

## Permissions {#permissions}

| To | You need |
|---|---|
| See the page and the badge | *view* on on-call teams |
| Change teams and rotations | *add*, *change* or *delete* on on-call teams |
| Plan shifts | *add*, *change* or *delete* on on-call shifts |
| Plan time away | the same on on-call time away, and *view* to see it |

Who is on call for a team can be seen by everybody who sees the team, with phone number and email. Site roles don't have these permissions,
because a team belongs to the tenant.

Use the API: [On-call API](../reference/api/on-call.md).
