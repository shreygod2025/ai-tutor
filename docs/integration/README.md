# TCY integration handoff

The integration is **one PDF per TCY topic, recordings and images as links inside that PDF, and a launch per student that names the category and the topic**. The lesson is published and prepared once; every student is taught from the stored lesson. It is the only way in.

- [The production pipeline](production-pipeline.md) (also as [a PDF](production-pipeline.pdf), regenerated with `python scripts/render-doc-pdf.py`): what runs on the host, the identifiers, how to build the PDF, publish a topic, launch a student, read the cost and erase a learner, with every JSON body. The worked examples are in [lesson-v1/](lesson-v1/).
- [HTTP API reference](api-reference.md): every route the tutor serves, by caller, with its credentials, request and response. [Error codes](errors.md) lists every refusal once. [openapi.yaml](openapi.yaml) is the machine-readable form, checked against the code by `npm run verify:openapi`.
- [Launch and token contract](launch-and-jwt.md): the verified claims, the launch fields and the erasure calls.
- [Machine-readable status](integration-status.json): the contract, where it is implemented, and its acceptance state. `productionAccepted` describes code admission when configured, not a completed deployment; `jointProductionAccepted` remains false until TCY and Shiftora accept it together on staging.

The publishing key and the signing key travel only between backends. The browser carries the signed token and the launch, and lands on the lesson with a session cookie. A student token cannot publish a lesson.

`npm run verify:tcy-handoff` checks the worked examples against the contract code: the publish request, the status answer, the launch, the token claims, and the launch fingerprint the guide prints.

This handoff is prepared locally. It has not been sent to TCY or deployed; example credentials and URLs are illustrative.
