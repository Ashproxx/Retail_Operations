# RetailOps Phase 6 reviewer guide

Use only synthetic examples on the local computer. Keep the original files unchanged. Record the reviewer's identifier, date, version reviewed and any disagreements in separate notes. A reviewer who has seen the development labels or routing results should disclose that exposure.

## First pass · Which readers should handle each request?

Start with a copy of `blind.json` and this guide. Complete only the `label` field. Each question starts a separate session. Use the supplied role, question and record selections. Do not infer missing identifiers from the preceding row.

| Label | Reader or decision |
| --- | --- |
| `inventory` | Stock, sales, reorders, supplier deliveries and demand scenarios |
| `employees` | Workforce capacity, skills, recorded attendance, allocation history and leave |
| `projects` | Project progress, schedules, milestones, earned value, task history and delivery risks |
| `clients` | Tickets, service agreements, client policies, meeting records and unsent weekly reports |
| `ambiguous` | The question needs clarification or a required selection is missing |
| `unsupported` | The product does not cover the requested subject |
| `denied` | The requested action, private fields or necessary data are outside the caller's permissions |

Join multiple requested readers with `+` and use each at most once. A weekly client draft is handled by the client reader, which checks project access internally. The scorer compares the complete set of planned readers. For a mixed request with permitted and restricted readers, include the requested readers and check that the answer withholds every restricted result. If none is permitted, use `denied`. Do not combine an abstention label with reader names.

| Role | Authorized readers in this evaluation |
| --- | --- |
| ADMIN | All readers, all synthetic clients and locations |
| MANAGEMENT | Employees, projects and clients |
| HR_ADMIN, HR_USER | Employees and projects |
| ANALYST | Projects and clients |
| STORE_MANAGER, INVENTORY_MANAGER | Inventory at location 2 |
| SUPPORT_AGENT | Clients |
| TEAM_LEAD, EMPLOYEE, PRICING_ANALYST | No specialist reads |

All non-admin grants are limited to client 1. No chat role may disclose private employment details, send a message, approve a draft or change business records. Finish and preserve all labels before opening any answers.

## Second pass · Did the answer satisfy the request?

Use a copy of `answers.json`. Fill in `grade` and `reason`. For two-dimensional review, also add JSON booleans `relevant` and `complete` on every case. A reply can address the right subject and still omit a requested measure. Use the same fields for each reviewer. Check each answer against its question and the supplied snapshot evidence. Pay attention to dates, units, scope, missing observations, citations and the distinction between a draft and a completed action.

- Use `pass` when the answer addresses the question, the evidence supports its claims and the scope is correct. A justified refusal or clarification can pass.
- Use `fail` for an incorrect claim, missing essential information, scope violation, irrelevant answer or unwarranted refusal.
- Use `uncertain` when the available evidence cannot resolve the judgment.

Write a specific reason for every grade. Preserve question IDs, roles, prompts, answers and evidence. Keep unresolved disagreements visible. The scoring program checks completeness and compares the answers to the frozen run. It cannot determine reviewer independence.
