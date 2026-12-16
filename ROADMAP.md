# Roadmap

croft is experimental. These are directions, not dates.

## Now

- Finish the comparison of the HPA with `croft scale`. Bursts are measured on three applications and a ramp on one ([#24](https://github.com/danielcristho/croft/issues/24)).
- Analyse which services take a burst, and compare syscall patterns across service roles ([#21](https://github.com/danielcristho/croft/issues/21), [#22](https://github.com/danielcristho/croft/issues/22)).
- Validate the operand metrics (bytes, connect destinations, socket I/O) against the syscall counts ([#18](https://github.com/danielcristho/croft/issues/18)).

## Next

- Estimate the offered load of a saturated pod from its in-flight requests and accept queue ([#11](https://github.com/danielcristho/croft/issues/11), [#66](https://github.com/danielcristho/croft/issues/66)).
- Calibrate `croft scale` automatically ([#33](https://github.com/danielcristho/croft/issues/33)).
- Describe what to scale in a `CroftScaler` resource instead of Helm values ([#34](https://github.com/danielcristho/croft/issues/34)).

## Later

- Explore exposing the signals to existing autoscalers, such as a KEDA external scaler.
- Decode syscall numbers on architectures other than x86_64.
- Record file descriptor types with CO-RE.
