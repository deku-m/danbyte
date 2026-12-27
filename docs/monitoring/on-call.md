---
icon: lucide/phone-call
---

# On-call

Plan who can be reached when something fails, and see who that is now. Find it under **Monitoring → On-call**.

Danbyte can [mail alerts](#alerts) to whoever is on call.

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

### Public holidays {#holidays}

Pick a calendar under **Public holidays** and a day in it no longer counts as the weekday it falls on. **Holidays** is then one of the days to choose
for the on-call hours, and for those of each [rotation](#rotations):

- With *Mon* to *Fri* nobody is on call on a holiday, until you also choose *Holidays*.
- A rotation on *Sat*, *Sun* and *Holidays* takes the holidays over from the one for the week. Put it above the other one.
- With all seven weekdays the holidays are included. A team that is always on call stays so.

**Edit calendars** opens the holiday calendars. They are the ones that [SLAs](../features/sla.md) use, so you fill in a holiday once. Changing a
calendar changes the days to come, not who was on call before.

### Several rotations {#rotations}

A team can have more than one rotation, such as one for the day and one for the night, or one for the weekend.

1. Fill in the first rotation and press **Add another rotation**. The two are then *Day* (08:00 to 20:00) and *Night* (20:00 to 08:00).
2. Change the names, the days and the hours to what you need, and add the people of the second one.

- Each rotation has its own people, length of a turn and handover.
- When two are on at the same time, the upper one counts. So put a *Weekend* rotation above one that is always on.
- When none is on, the shift is [empty](#empty-shifts), except outside the on-call hours of the team.
- The turn of somebody away goes to the next person of the same rotation.
- For a whole day, let the hours start and end at the same time, such as 00:00 to 00:00.

The calendar shows a line for each rotation.

## Plan a shift {#shifts}

Press **Add shift**, or select a bar in the calendar to cover for that person. A shift goes before the rotation. When somebody else
is on call at that time, it is a *cover* and goes before other shifts too. Of two covers, the one you planned last counts.

When the team has several rotations, choose under **Rotation** whether the shift is for one of them, such as only the nights of that week,
or for all of them. Removing a rotation removes the shifts that were planned for it.

A shift that is over can't be changed.

## Time away {#time-away}

Press **Time away** and fill in who and which days. Their turns, in every team, go to the person under **Covered by**, or else to the
next person in the rotation who is there.

## Empty shifts {#empty-shifts}

Above the calendar are the times in the next 28 days when nobody is on call. **Fill it** plans a shift for that time. A shift is empty when:

- nothing is planned,
- everybody who could take the turn is away,
- the account of the person was deactivated or deleted. Their turns aren't given to somebody else by themselves.

## Alerts to the person on call {#alerts}

1. Open **Monitoring → Alerts → Channels** and add a [channel](notifications.md#add-a-channel) of type **Email**, or edit one.
2. Pick one or more teams under **On-call teams**.
3. Save, and press **Send test** to mail whoever is on call now.

The **Minimum severity** and the other filters of the channel decide which alerts are sent. Each mail says why the person gets it.

| When | Who gets the alert |
|---|---|
| Somebody is on call | That person |
| Nobody is on call, or the person has no email address or no access to this tenant any more | The contact under **If nobody is on call** |
| Outside the on-call hours | What **Alerts at other times** of the team says |

**Alerts at other times** either go to the fallback contact, or wait until the hours begin. An alert that waited is sent then, if it still
fires and nobody acknowledged it. Other messages of the channel, such as a failed backup, don't wait: they go to whoever is on call next.

A reminder goes to who is on call at that moment. When the alert is resolved, everybody who was mailed about it hears so, also after a
handover. The addresses on the channel itself always get everything.

### Test it {#test}

To see that alerts reach somebody, open the **Teams** tab and press **Send a test email** beside the team. Pick anybody of the team: a person in a rotation,
the second person, the fallback contact or somebody with a planned shift. When an alert wouldn't reach them, Danbyte says why, such as an
account without access to this tenant. **Send test** on a [channel](notifications.md#add-a-channel) mails whoever is on call now.

### When nobody acknowledges {#pass-on}

An alert that nobody acknowledged goes to the next person after 15 minutes: first the **Second person** of the team, and 15 minutes later the
fallback contact. Without a second person it is the next one in the rotation. When somebody else came on call meanwhile, that person is
mailed first. Change the time, or turn it off, under **If nobody acknowledges an alert** on the team.

It stops when somebody acknowledges the alert, when it is resolved, and while it is silenced or flapping. Outside the on-call hours of a team
that lets its alerts wait, nothing is passed on.

### Acknowledge from the mail {#acknowledge}

Each mail to somebody on call has an **Acknowledge** button. It opens a page with the alerts of that mail and works without signing in.
Nothing is acknowledged until you press the button there. The link is personal: the alert says who acknowledged it. It works for 30 days,
and stops working when the account of that person is deactivated or loses access to the tenant. It needs the [address of Danbyte](../features/email.md#address-of-danbyte).

### History of an alert {#history}

Press **History** beside an alert under **Monitoring → Alerts** to see who was emailed about it, when and why, and who acknowledged it.
Names of people on call are shown to users who may view on-call teams. Alerts that were sent before this version have no history.

### Good to know

A contact whose account was deactivated gets no mail. Pick another fallback contact when that happens to yours. A team that a channel mails
can't be deleted: take it off the channel first.

## Microsoft Teams {#teams}

A [Microsoft Teams channel](notifications.md#add-a-channel) can have **On-call teams** too. Each alert there then mentions who is on call, or the
fallback contact when nobody is, so that they get a notification of Teams. Nobody is mentioned when an alert is resolved, or outside the hours of a
team that lets its alerts wait. The message itself is always posted.

- **Acknowledge** in the message opens Danbyte. You sign in, see the alerts and confirm. Everybody in the channel can press it; the alert says who
  did. It is there for up to 40 alerts at once, and needs the [address of Danbyte](../features/email.md#address-of-danbyte).
- **Post when the shift changes** says in the channel who came on call and until when.

Teams finds somebody by the address they sign in to Microsoft with. Danbyte uses their email address. When yours is another one, fill it in under
**Preferences → Profile → Microsoft Teams**. Somebody who isn't a member of the team in Microsoft Teams can't be mentioned.

## PagerDuty {#pagerduty}

[PagerDuty](https://www.pagerduty.com) is a paid service that calls, texts and sends notifications to phones. Danbyte works without it.

With an API key on a [PagerDuty channel](notifications.md#pagerduty):

- **Acknowledge in both places.** Acknowledging an alert in Danbyte acknowledges its incident in PagerDuty, and the other way around. Danbyte asks
  PagerDuty every minute, so it doesn't have to be reachable from the internet. Taking an acknowledgement back in Danbyte stays in Danbyte.
- **A schedule from PagerDuty.** Edit the team, choose *PagerDuty* under **Schedule kept in** and pick the **Schedule**. The badge, the page, the
  calendar and the API then show who is on call there, up to four months ahead.

For a team with its schedule in PagerDuty:

- Danbyte never changes the schedule. Plan shifts and time away in PagerDuty.
- PagerDuty alerts who is on call and decides who is next. Danbyte sends the team no emails, so nobody is alerted twice. An email channel can't
  have such a team. A Microsoft Teams channel can, and mentions who is on call.
- People are matched by their email address. Somebody that Danbyte doesn't know gets a contact.
- When several people are on call at the same time, Danbyte shows one of them.
- When PagerDuty doesn't answer, the last schedule that was read stays. After 15 minutes the page says so, with the reason.

## Emails about your shifts {#shift-emails}

A user of Danbyte gets an email the day before their shift, when it begins and when it is over. The email at the beginning lists the open
alerts of the team, with a link to acknowledge them. Nights and weekends outside the on-call hours of a team don't cut a shift in parts,
and a week of nights is one shift too.

Choose which of them you get under **Preferences → Profile → On-call emails**. Contacts without an account don't get these emails, only alerts.

## In your calendar {#calendar}

**Organization → Calendar** shows who is on call too, when you turn on **On-call** there.

To see shifts in Outlook, Google Calendar or on your phone:

1. Open the **Teams** tab and press **Calendar link** beside the team.
2. Press **Make a link**. Turn on **Only my shifts** to leave out those of others.
3. Copy the link and subscribe to it in your calendar app.

The calendar has the last 30 days and the next 180. How often it is refreshed is up to the app; Google can take a day.

The link is yours and shows what you may see. Whoever has it can read that calendar, and nothing else. **Stop the link** ends it, and so does making a
new one. It also ends when your account is deactivated or you may no longer view the team. Outlook and Google fetch it from the internet, so your
Danbyte must be reachable from there. An app on your own computer or phone only has to reach it itself.

## The badge {#the-badge}

**On-call** in the top bar is **Active** when at least one team has somebody on call. Select it for a short list with buttons to call and
mail. Turn it off, or hide it while nobody is on call, under **Settings → Monitoring → Alerts → On-call**.

## The past {#the-past}

Danbyte keeps who was on call. A new rotation, a changed shift or a deleted account changes what comes, never what was. Deleting a team
deletes its past too.

## Report of hours {#report}

The **Report** tab shows how many hours each person was on call, for a month, a quarter, a year or days that you choose. Use it to pay or to
divide on-call work fairly.

- **Hours** are all hours on call. The hours in a weekend and on a [public holiday](#holidays) are a part of them. A holiday in a weekend counts
  as a holiday only.
- **Still to come** is the part of the hours that is planned.
- **Alerts** are those that Danbyte emailed to the person, also as the second person or the fallback contact.
- *Nobody* are the hours of [empty shifts](#empty-shifts).
- Days run from midnight to midnight in the time zone of the team. A shift that goes on at the edge of the period is cut there.

**Download CSV** saves the table for a spreadsheet. The hours start on the day the team was made in Danbyte. Which days were a holiday is read from the
calendar as it is now.

## Permissions {#permissions}

| To | You need |
|---|---|
| See the page, the report and the badge | *view* on on-call teams |
| Send a test email to somebody of a team | *change* on on-call teams |
| Change teams and rotations | *add*, *change* or *delete* on on-call teams |
| Plan shifts | *add*, *change* or *delete* on on-call shifts |
| Pick a schedule of PagerDuty | *change* on on-call teams and *view* on notification channels |
| Pick a calendar with public holidays | *change* on on-call teams and *view* on holiday calendars |
| Plan time away | the same on on-call time away, and *view* to see it |

Who is on call for a team can be seen by everybody who sees the team, with phone number and email. Site roles don't have these permissions,
because a team belongs to the tenant.

Use the API: [On-call API](../reference/api/on-call.md).
