# Fixture applicability evidence

The mini cell and both finance fixtures exercise different parts of the same CellKit contract. The owning JUnit reports identify the Python implementation behind each case so Core can verify applicable coverage across the three sessions.

## Acceptance criteria

- **AC-01** A test that finds a capability absent from its cell or resource spec records the fixture requirement and skips that instance. An ordinary skip carries no fixture requirement.
- **AC-02** Core accounts for a fixture omission only when a different instance of the same implementation passes in a selected suite. An unexplained skip, missing witness, deselection, or failed suite blocks the result.
- **AC-03** The mini cell includes an exact decimal field so the shared contract exercises decimal input validation and storage round trips. The finance fixtures exercise the corresponding money field behavior.

Run all three sessions with JUnit output using `junit_family=xunit1`. The owning reports identify the implementation with `cellkit.test_function` and mark a missing fixture capability with `cellkit.not_applicable`.
