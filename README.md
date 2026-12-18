# Positive and Reverse Coupled Elastocaloric Cooling

This project provides MATLAB and Python source for studying a coupled
elastocaloric cooling loop. The model combines solid-state actuation, routed
fluid transport, heat exchange, pressure control, and constitutive state
updates in one cycle-based simulation framework.

![System overview](docs/system_overview.png)

The overview shows the principal Simulink signal and hydraulic connections,
including the solid-state actuation stages, heat exchangers, fluid buffers,
pressure commands, and measured model outputs.

## Project Structure

- `gx101r1_R69_remote/` contains the model-building functions, state-update
  routines, Simulink integration helpers, analysis utilities, and verification
  programs.
- `gx101r1_R69_remote/verification/` contains focused checks for initialization,
  transport direction, conservation, controller behavior, and cycle
  repeatability.
- `docs/system_overview.png` is a high-level view of the coupled model.

## Model Scope

The simulation advances the solid and fluid states through prescribed thermal
and mechanical stages. It tracks pressure, mass flow, temperature, phase
state, constitutive response, and stored energy. The analysis routines compare
cycle endpoints and conservation quantities to identify periodic behavior and
to separate hydraulic, thermal, and constitutive effects.

Generated simulation outputs, machine-specific records, local project-state
metadata, and large binary archives are intentionally excluded from the public
source tree. Outputs can be generated from the tracked source and stored
outside the repository.

No license is declared at this time.
