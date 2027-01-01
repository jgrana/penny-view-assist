# To-dos with a due date, by voice (pc-b96cc2d1, 2027-01-01)

`penny/todo_due.py`. Home Assistant's own "add to a list" command (`HassListAddItem`) only knows a name, so a day that was said ended up
in the name. This stands in front of that command, as `own_timers.py` does for timers, and gives it `due`:

- Claude sees the same tool with a `due` field (a day, or a day and time). With the exact name of a to-do that is already on the list it
  changes that one's day; `none` takes the day away. A day that is over is refused, with today's date in the answer.
- Without `due`, a day at the end of the words counts: today, tomorrow, a weekday, "next Friday" (the one in next week), "January 20".
  After "for", "every" and the like it stays in the name. Groceries never get a date.
- Service `view_assist.penny_todo` (list, item, due; returns item, due, say) does the same for automations. Home Assistant's "add a task"
  automation calls `todo.add_item` itself and has to be changed to this service, or its quick phrases keep the day in the name.
- Tests: `penny/tests/test_todo_due.py`. The wall groups by this date: penny-beacon `docs/penny/pc-b96cc2d1.md`.
