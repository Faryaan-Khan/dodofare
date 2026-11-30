# DodoFare engineering documentation

Software and requirements engineering artefacts for DodoFare. Diagrams are written in Mermaid and render
directly on GitHub.

| Document | Contents |
| --- | --- |
| [Software Requirements Specification](SRS.md) | Purpose, scope, stakeholders, numbered functional (FR) and non-functional (NFR) requirements with acceptance criteria and MoSCoW priorities |
| [Use cases and user stories](use-cases.md) | Use-case diagram, main use cases, user stories traced to requirements |
| [Architecture](architecture.md) | C4-style context and container diagrams, sequence diagrams (search, alert lifecycle, magic link), ER diagram, alert state diagram, deployment |
| [Architecture decision records](adr/) | [0001 Fare data](adr/0001-fare-data-travelpayouts.md) · [0002 Render + Neon](adr/0002-render-and-neon.md) · [0003 Deploy after CI](adr/0003-deploy-hook-after-ci.md) · [0004 Email via Brevo](adr/0004-email-via-brevo.md) |
| [Test plan and traceability](test-plan.md) | Test strategy and a matrix mapping every requirement to automated tests |
| [Risks and limitations](risks.md) | Risk register with mitigations; known limitations |

See also [SECURITY.md](../../SECURITY.md) and the [CHANGELOG](../../CHANGELOG.md).


For maintainers: [project log and handover](../maintainers/PROJECT_LOG.md) · [planned task: custom domain and going private](../maintainers/TASK-private-repo-and-domain.md)
