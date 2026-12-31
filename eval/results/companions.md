# Companion defaults

Keeps a companion on the default path only when the eval scores moved.

- Core loop suite hits: 10/10
- `docindex` default: yes (592 vs 89308 tokens)
- `repomem` default: yes
- `shellslim` default: yes (74.1% fewer tokens on the failing pytest)
- `sessionattach` default: no
- `localcache` default: no

| Tool            | Default | Why                                                                                                          |
| :-------------- | :------ | :----------------------------------------------------------------------------------------------------------- |
| `docindex`      | yes     | API lookup used fewer tokens than reading lockfile and package files.                                        |
| `repomem`       | yes     | precheck returned a gotcha that source search could not see, and a later catalog/MEMORY lookup recovered it. |
| `shellslim`     | yes     | Failing pytest output compressed before frames were mapped.                                                  |
| `sessionattach` | no      | None of the 10 coding tasks needed a live Chrome, tmux, DB, or debugger session.                             |
| `localcache`    | no      | None of the 10 coding tasks needed a spilled tool result.                                                    |
