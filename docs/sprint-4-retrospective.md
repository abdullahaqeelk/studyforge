# Sprint 4 Retrospective

**Project** StudyForge, EC-360 Software Engineering  
**Sprint** 27 November to 6 December 2026  
**Scrum Master** Muhammad Husnain  
**Product Owner** Abdullah Aqeel Khan

## Sprint outcome

Jira showed all four Sprint 4 stories Done on 6 December, for 16 of 16 planned points and zero remaining. All four story implementations reached main. The sprint goal was partially met. The app tracks performance by topic and recommends what to practise next, but question generation still uses the full document. [SF-22](https://abdullahaqeelk.atlassian.net/browse/SF-22) tracks generating questions from the recommended topic.

| Story | Owner | Points | Merge evidence |
|---|---|---:|---|
| SF-18 Topic-level performance tracking | Abdullah Aqeel Khan | 5 | [Contract #16](https://github.com/abdullahaqeelk/studyforge/pull/16), [implementation #18](https://github.com/abdullahaqeelk/studyforge/pull/18) |
| SF-19 Adaptive topic selection | Muhammad Husnain | 5 | [Planner #17](https://github.com/abdullahaqeelk/studyforge/pull/17) |
| SF-20 Session history and progress | Usman Irshad | 3 | [Progress #19](https://github.com/abdullahaqeelk/studyforge/pull/19) |
| SF-21 Full UI integration and polish | Mubeen Malik | 3 | [Integration #20](https://github.com/abdullahaqeelk/studyforge/pull/20) |

## What went well

- The [performance contract](performance-contract.md) and executable fixtures landed on 29 November. The Planner used that shared interface and merged on 1 December, ahead of the production store. This gave dependent work a clear starting point earlier than in Sprint 3.
- The Progress view uses a single snapshot for history and performance figures. Ungraded attempts stay visible in history without reducing accuracy.
- The integrated Practice flow uses explicit submission. Automated tests verify that Streamlit reruns do not record duplicate attempts and that questions which fail grounding do not receive a score.

## What to improve

- The tracking implementation, Progress view and UI integration merged within approximately 79 minutes across 5–6 December. That left a short window for integrated review.
- A manual check found that the UI called an unpractised topic the weakest, even though the Planner prioritises unseen topics first. [PR #21](https://github.com/abdullahaqeelk/studyforge/pull/21) contains the wording correction and regression tests.
- The recommendation currently stops at the UI. SF-22 calls for passing the selected chunks into question generation, preserving full-store grounding, and testing the entire workflow with a document containing two topics.
- The scheduled 30 November and 3 December burndown captures and the 2 December checkpoint record were unavailable for this retrospective.

## Verification and velocity

The command `python -m pytest -q -rs` reported **464 passed, 1 skipped** on [330eaf4](https://github.com/abdullahaqeelk/studyforge/commit/330eaf4226e324a6096edfa522de0a6c51f345fa). The live Gemini smoke test was skipped because no usable API key was configured.

| Sprint | Planned | Done |
|---|---:|---:|
| 1 | 25 | 25 |
| 2 | 16 | 16 |
| 3 | 16 | 16 |
| 4 | 16 | 16 |

The four-sprint average is 18.25 points. Sprint 4 uses the sprint plan and the 6 December Jira board snapshot. Jira’s velocity report still listed Sprints 1–3 when captured, and its burndown log showed Sprint 4 estimates were entered after the start. Use `project = SF AND sprint = "SF Sprint 4" ORDER BY key ASC` to reproduce the issue list.

## P-3 and P-4 handoff

- Describe topic recommendation and topic-conditioned generation as distinct capabilities in the final report. Track the latter under SF-22.
- Rehearse P-4 on the intended demo revision with a sample PDF, both answer types, the resulting history and the Planner’s topic recommendation.
- Export Jira’s final velocity report after the sprint is closed.

This record is based on Jira, repository history and the automated test run. Retrospective meeting attendance was not recorded here.
