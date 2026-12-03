---
name: livesqlbench
description: "Rules for tasks on a PostgreSQL database documented by a knowledge base: tasks whose answer is the result of a SELECT query, and tasks that create objects (tables, views, functions) or change data. Check the final SQL against each rule before submitting it."
---

# Rules for the final SQL

This Skill has two sections. "Query-result tasks" is for tasks whose answer is the result of a
query (a SELECT). "Tasks that create objects or change data" is for tasks that build tables,
views or functions, or modify rows.

## Query-result tasks

For these tasks these rules win over the other Skills: add no `COALESCE` and no `NULLS LAST`
that the task does not ask for.

### Read the task literally

- Sort only by the keys the task gives, in the direction it gives. Add no tie-breaking sort key
  and do not flip a direction.
- When the task asks for an "ID" of the listed rows, return the primary key column of the table
  that stores those rows (and their filters); do not join another table for its display id.
  When it asks for "the associated X", return that entity's name column, not its key.
- Return only the columns the task asks for. Keep date and timestamp values in their native
  types: do not format them as text.
- Add no filter, deduplication, `COALESCE` or `NULLS LAST` that the task does not ask for.
- Return values as computed: do not multiply a ratio or `PERCENT_RANK()` by 100 unless the task
  or knowledge base asks for a percentage; do not rewrite returned text with `TRIM`, `UPPER` or
  the like; add no `ORDER BY` inside `json_agg` or `string_agg` that the task does not ask for.
- Where integer division could happen, use a decimal literal (`/3.0`).

### Joins and windows

- Join two tables only on a foreign key the schema declares or a reference column they share.
  Do not equate two tables' surrogate id columns because the values look alike; add no second
  equality key the relationship does not need; do not join a child table to count base entities.
- For `LAG`, `LEAD` and other previous/next logic, `PARTITION BY` the entity that owns the rows.

### Use the knowledge base exactly

- Apply every condition and formula the knowledge base defines exactly as written: no scaling
  (percent vs fraction) and no swapping in a column with a similar name. When a definition gives
  a formula or names a source table, compute it from the base columns: a stored derived column
  with a similar name may disagree with the formula.
- Apply a knowledge-base banding with its stated bounds exactly; put everything else in `ELSE`.
- When the task lists a "qualifying" set the knowledge base defines, apply every condition of
  that definition to the listed rows.
- Compute each value at the grain the definition gives first, then aggregate.
- Compute a rank before filtering rows.

### Dates, order and logs

- For "how many days ago", "how many years since" or an age, anchor on the current date when
  the task gives no reference date. For whole years, use
  `EXTRACT(YEAR FROM AGE(CURRENT_DATE, d))`.
- For "most recent" or "latest", order by the event timestamp, not by a surrogate id.
- A "log" with no base is the natural log: use `ln` (PostgreSQL's `log()` is base 10).

### Before submitting

- Keep floating-point values in their native type; cast to `numeric` only for the final
  two-argument `ROUND`, which needs it: write `ROUND(x::numeric, 2)`.
- Run the final SQL exactly as you will submit it, once.
- If a column has the same value on every row, the result is nearly the whole table, or the
  result is empty, re-read the definitions before submitting.

## Tasks that create objects or change data

- Use every identifier the task gives exactly as given. In outputs, keep the schema's column
  names: no new aliases or abbreviations. Name a new table, view, function or column the task
  does not name in snake_case after the full concept it represents, without abbreviations.
- When adding a new key to a JSON column, put it at the top level unless the task gives a path.
