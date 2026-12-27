---
icon: lucide/phone-call
---

# On-call API

The endpoints behind [on-call](../../monitoring/on-call.md), under `/api/oncall/`. Every field with its type is in the
[OpenAPI reference](../api.md) on your own Danbyte.

| Call | What it does |
|---|---|
| `GET current/` | Who is on call now, for each team |
| `GET schedule/?start=<day>&end=<day>` | Who was, is and will be on call. At most 100 days. `end` is not included |
| `GET report/?start=<day>&end=<day>` | Hours on call of each person. At most 400 days. `end` is not included. Filter `team` |
| `teams/` | Teams with their `rotations` |
| `POST teams/preview/` | The coming turns of a rotation that isn't saved |
| `shifts/` | Shifts planned by hand. Filters `team`, `ends_after=<time>` |
| `time-away/` | Time away. Filter `ends_after=<time>` |
| `teams/<id>/calendar-link/` | Your own link to a team's calendar. `POST` makes one and answers once with its `path`, and with `mine` for only your shifts. `GET` says when it was made, `DELETE` ends it |
| `teams/<id>/test-mail/` | `GET` lists whom alerts of the team can go to. `POST` with a `contact_id` mails one of them a test |
| `GET calendar.ics?key=<key>` | Behind that link. Needs no sign-in |
| `POST acknowledge/` | Behind the link in a mail. Takes its `token` instead of a sign-in, and acknowledges with `confirm: true` |
| `GET pagerduty-schedules/?channel=<id>` | The schedules in PagerDuty (`id`, `name`), read with the API key of that channel |
| `POST people/` | The contact of a user (`user_id`), made when they have none |

## Who is on call {#current}

```json
{
  "active": true,
  "badge": {"show": true, "hide_inactive": false},
  "teams": [{
    "team": {"id": "…", "name": "Network", "color": "#2563eb", "time_zone": "Europe/Amsterdam",
             "schedule_from": "danbyte", "rotations": [{"id": "…", "name": ""}]},
    "state": "on",
    "contact": {"id": "…", "name": "Sanne de Vries", "email": "…", "phone": "…"},
    "instead": null,
    "source": "rotation",
    "reason": "",
    "rotation": "",
    "starts_at": "2026-01-05T07:00:00Z",
    "ends_at": "2026-01-12T07:00:00Z",
    "fallback": {"id": "…", "name": "NOC desk", "email": "…", "phone": "…"},
    "use_fallback": false,
    "next": {"contact": {"id": "…", "name": "Jonas Keller"}, "starts_at": "2026-01-12T07:00:00Z"}
  }]
}
```

- `state` is `on`, `nobody` or `off`. `off` is outside the hours of the team.
- When `use_fallback` is true nobody is on call. Contact `fallback`.
- `source` is `rotation`, `shift`, `cover`, `none` or `off`.
- `instead` is whose turn it was. `reason` says why: `away`, or `account` when that account is no longer active.
- `rotation` is the name of the rotation it is a part of. It is empty when the team has only one, and for a shift that is in none.
- `ends_at` is null when nothing is planned to change.
- `outdated` is empty, or says why a schedule kept in PagerDuty could not be read since `outdated_since`.

`schedule/` has the same fields for each stretch of time, in `teams[].segments`. The stretches follow each other without gaps. The first and
the last can reach outside the days you asked for. A schedule kept in PagerDuty is known for 120 days ahead and stops there.

## Hours on call {#report}

`report/` answers with `rows`, one for each person in each rotation of a team:

```json
{
  "team": {"id": "…", "name": "Network"},
  "rotation": "Night",
  "contact": {"id": "…", "name": "Sanne de Vries"},
  "shifts": 2,
  "hours": 168.0,
  "weekend_hours": 48.0,
  "holiday_hours": 12.0,
  "planned_hours": 0.0,
  "alerts": 5
}
```

`weekend_hours`, `holiday_hours` and `planned_hours`, what is still to come, are parts of `hours`. `contact` is null for the hours when nobody was on
call though somebody should have been. Its `id` is null for somebody whose contact is deleted.

## A team {#teams}

```http
POST /api/oncall/teams/
Authorization: Token <token>

{
  "name": "Network",
  "time_zone": "Europe/Amsterdam",
  "fallback_id": "…",
  "rotations": [{
    "name": "",
    "member_ids": ["…", "…"],
    "turn_days": 7,
    "starts_on": "2026-01-05",
    "handover_at": "08:00",
    "hours_days": [],
    "hours_from": null,
    "hours_to": null
  }],
  "hours_days": [0, 1, 2, 3, 4],
  "hours_from": "08:00",
  "hours_to": "18:00",
  "holiday_calendar_id": null,
  "off_hours_alerts": "fallback",
  "pass_on_minutes": 15,
  "second_id": null
}
```

- `member_ids` are contacts, in the order of their turns.
- With more than one rotation, each needs a `name`. The first one that is on at a time counts. Their `hours_*` work as those of the team, and
  an empty `hours_days` is always.
- A change without `rotations` leaves them as they are. With it, the list replaces the old one: give the `id` of a rotation to keep it, and
  leave out what should go. `[]` takes all away.
- `hours_days` is empty for day and night. 0 is Monday and 7 a public holiday. All seven weekdays have the holidays in them.
- `holiday_calendar_id` is a [holiday calendar](sla.md). A day in it is a holiday and not the weekday it falls on.
- `off_hours_alerts` is what happens with alerts outside the hours: `fallback` sends them to the fallback contact, `wait` keeps them until the
  hours begin.
- `pass_on_minutes` is how long an alert waits for somebody to acknowledge it before the next person gets it. 0 is never. `second_id` is who
  that is; `null` is the next person of the rotation.
- For a schedule that is kept in PagerDuty, set `pagerduty_channel_id` and `pagerduty_schedule`, the ID of the schedule there. `schedule_from` is
  `pagerduty` then, and the rotation, the hours and `pass_on_minutes` don't count. `pagerduty_synced_at` is when it was last read and
  `pagerduty_error` why it couldn't be. Set `pagerduty_schedule` to `""` to go back. Shifts can't be planned for such a team.
- A team that a channel mails can't be deleted. The answer is 400 with the names of the channels.
- A contact in a rotation, or one that is a `fallback`, can't be deleted. The answer is 409.

A shift takes `team_id`, `contact_id`, `starts_at`, `ends_at` and `note`. With `rotation_id` it only counts while that rotation is on. Without `is_cover`, Danbyte sets it when somebody else would be on
call. Time away takes `contact_id`, `cover_id`, `starts_at` and `ends_at`. Neither can start in the past or end more than 5 years ahead.

## Mail alerts to a team {#alerts}

Set `oncall_team_ids` on a [channel](monitoring.md#channels) of kind `email`. It replaces the teams that were there. The channel answers with
`oncall_teams`. With a team, `config.recipients` may be empty.

A channel of kind `teams` takes `oncall_team_ids` too, and mentions who is on call. With `oncall_shift_changes` it also says when somebody else
comes on call.
