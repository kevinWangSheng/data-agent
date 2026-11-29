---
name: livesqlbench
description: "Rules for tasks whose answer is the result of a SELECT query on a PostgreSQL database documented by a knowledge base. Check the final SQL against each rule before submitting it."
---

# Query-result tasks: rules for the final SQL

These rules are for tasks whose answer is the result of a query (a SELECT). For such tasks
these rules win over the other Skills: add no `COALESCE` and no `NULLS LAST` that the task
does not ask for.

## Read the task literally

- Sort only by the keys the task gives, in the direction it gives. Add no tie-breaking sort key
  and do not flip a direction.
- When the task asks for an "ID", return the primary key column. When it asks for "the
  associated X", return that entity's name column, not its key.
- Return only the columns the task asks for. Keep date and timestamp values in their native
  types: do not format them as text.
- Add no filter, deduplication, `COALESCE` or `NULLS LAST` that the task does not ask for.

## Use the knowledge base exactly

- Apply every condition and formula the knowledge base defines exactly as written: no scaling
  (percent vs fraction) and no swapping in a column with a similar name.
- Compute each value at the grain the definition gives first, then aggregate.
- Compute a rank before filtering rows.

## Dates and ages

- For "how many days ago", "how many years since" or an age, anchor on the current date when
  the task gives no reference date. For whole years, use
  `EXTRACT(YEAR FROM AGE(CURRENT_DATE, d))`.

## Before submitting

- Two-argument `ROUND` needs `numeric`: write `ROUND(x::numeric, 2)`.
- Run the final SQL exactly as you will submit it, once.
- If a column has the same value on every row, the result is nearly the whole table, or the
  result is empty, re-read the definitions before submitting.
