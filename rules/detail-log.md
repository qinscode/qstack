## Detailed log (on for this developer)

qstack logs its own commands. Add what a command cannot know: when the workflow itself costs you a
detour, write it down once, after it is solved or given up on:

`python3 -I "{{PLUGIN_ROOT}}/bin/qstack" log --where "<skill, command, rule or CI job>" --problem "<what went wrong>" --cause "<why>" --fix "<what solved it, or open>" --minutes <cost>`

- **Worth an entry:** a qstack command that failed or misled you; a skill or rule that was unclear,
  wrong or in conflict with another; a step repeated or done by hand; a red check the change did not
  cause; a wait nobody needed; the developer correcting how you work.
- **Not:** bugs in the project's code, or work that went as planned.
- One or two plain sentences per field. No secrets, personal data or customer data.
