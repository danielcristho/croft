//! The scaler loop: reads every collector's /metrics, sums the Deployment's request rate and sets its replicas.

use std::{
    collections::HashSet,
    thread,
    time::{Duration, Instant},
};

use anyhow::{Context, anyhow};
use log::{debug, info, warn};
use serde_json::{Value, json};

use crate::{
    cli::ScaleArgs,
    decision::scaler::{self, Calibration, Confirm, Repeats, ScaleDown, StepUp},
    pipeline::metrics,
    runtime::{http, kube::Api},
};

struct Target {
    replicas: u32,
    cpu_request_cores: f64,
    containers: HashSet<String>,
}

pub fn execute(args: &ScaleArgs) -> anyhow::Result<()> {
    let api = Api::connect(args.api.as_deref())?;
    let calibration = Calibration {
        syscall: args.syscall.clone(),
        calls_per_request: args.calls_per_request,
        cpu_seconds_per_request: args.cpu_per_request_ms / 1000.0,
        target_utilization: args.target,
    };
    let mut confirm = Confirm::new(args.confirm_polls);
    let interval = Duration::from_secs(args.interval);
    let mut scale_down =
        ScaleDown::new(args.scale_down_window.div_ceil(args.interval.max(1)) as usize);
    let mut step_up = StepUp::new(
        args.max_step_up,
        args.max_step_up_percent,
        args.step_up_period.div_ceil(args.interval.max(1)) as usize,
    );
    let mut repeats = Repeats::default();
    info!(
        "scaling {}/{} through {} from {} per request ({} ms CPU, {} calls), target {}, confirm {} polls, scale down after {} s{}",
        args.namespace,
        args.deployment,
        api.address(),
        args.syscall,
        args.cpu_per_request_ms,
        args.calls_per_request,
        args.target,
        args.confirm_polls,
        args.scale_down_window,
        if args.dry_run { ", dry run" } else { "" }
    );
    loop {
        let started = Instant::now();
        if let Err(e) = poll(
            args,
            &api,
            &calibration,
            &mut confirm,
            &mut scale_down,
            &mut step_up,
            &mut repeats,
        ) {
            warn!("scale poll: {e:#}");
        }
        thread::sleep(interval.saturating_sub(started.elapsed()));
    }
}

fn poll(
    args: &ScaleArgs,
    api: &Api,
    calibration: &Calibration,
    confirm: &mut Confirm,
    scale_down: &mut ScaleDown,
    step_up: &mut StepUp,
    repeats: &mut Repeats,
) -> anyhow::Result<()> {
    let target = target(args, api)?;
    let addresses = collector_addresses(args, api)?;
    let pages: Vec<String> = addresses
        .iter()
        .filter_map(|ip| {
            let url = format!("http://{ip}:{}/metrics", args.metrics_port);
            http::get(&url, None).map_err(|e| debug!("{e:#}")).ok()
        })
        .collect();
    if pages.len() < addresses.len() || addresses.is_empty() {
        scale_down.restart();
    }
    let samples: Vec<metrics::Sample> =
        pages.iter().flat_map(|text| metrics::parse(text)).collect();
    let rate = scaler::requests_per_sec(&samples, &target.containers, calibration);
    let needed = scaler::needed(
        rate,
        target.cpu_request_cores,
        calibration,
        args.max_replicas,
    );
    debug!(
        "rate={rate:.1}/s needed={needed} replicas={}",
        target.replicas
    );
    repeats.settle(needed, target.replicas);
    // let up = confirm.step(needed, target.replicas);
    let ceiling = step_up.ceiling(target.replicas);
    let up = confirm
        .step(needed, target.replicas)
        .map(|replicas| replicas.min(ceiling))
        .filter(|&replicas| replicas > target.replicas);
    let down = scale_down.step(needed, target.replicas);
    let (direction, replicas) = match (up, down) {
        (Some(replicas), _) => ("up", replicas),
        (None, Some(replicas)) => ("down", replicas),
        (None, None) => return Ok(()),
    };
    // A dry run leaves the replicas as they were, so the same decision comes back every confirm window.
    if args.dry_run && !repeats.is_new(target.replicas, replicas) {
        debug!(
            "scale {direction} from={} to={replicas} rate={rate:.1}/s, repeated",
            target.replicas
        );
        return Ok(());
    }
    info!(
        "scale {direction} from={} to={replicas} rate={rate:.1}/s",
        target.replicas
    );
    if !args.dry_run {
        let path = format!(
            "/apis/apps/v1/namespaces/{}/deployments/{}/scale",
            args.namespace, args.deployment
        );
        api.merge_patch(&path, &json!({"spec": {"replicas": replicas}}).to_string())?;
    }
    Ok(())
}

// target reads the Deployment's replicas, CPU request and the container ids of its pods.
fn target(args: &ScaleArgs, api: &Api) -> anyhow::Result<Target> {
    let path = format!(
        "/apis/apps/v1/namespaces/{}/deployments/{}",
        args.namespace, args.deployment
    );
    let deployment: Value = serde_json::from_str(&api.get(&path)?).context("parse deployment")?;
    let replicas = deployment["spec"]["replicas"].as_u64().unwrap_or(1) as u32;
    // The HPA's utilization is relative to the request, so the scaler sizes replicas against it too.
    let cpu_request_cores =
        deployment["spec"]["template"]["spec"]["containers"][0]["resources"]["requests"]["cpu"]
            .as_str()
            .and_then(scaler::cpu_cores)
            .ok_or_else(|| anyhow!("{} has no CPU request", args.deployment))?;
    let selector = match_labels(&deployment["spec"]["selector"]["matchLabels"]);
    let containers = pods(api, &args.namespace, &selector)?
        .iter()
        .flat_map(|pod| {
            pod["status"]["containerStatuses"]
                .as_array()
                .cloned()
                .unwrap_or_default()
        })
        .filter_map(|status| {
            let id = status["containerID"].as_str()?;
            Some(id.split_once("://").map_or(id, |(_, id)| id).to_string())
        })
        .collect();
    Ok(Target {
        replicas,
        cpu_request_cores,
        containers,
    })
}

fn collector_addresses(args: &ScaleArgs, api: &Api) -> anyhow::Result<Vec<String>> {
    Ok(
        pods(api, &args.collectors_namespace, &args.collectors_selector)?
            .iter()
            .filter_map(|pod| pod["status"]["podIP"].as_str().map(str::to_string))
            .collect(),
    )
}

fn pods(api: &Api, namespace: &str, selector: &str) -> anyhow::Result<Vec<Value>> {
    let selector = selector.replace('=', "%3D").replace(',', "%2C");
    let path = format!("/api/v1/namespaces/{namespace}/pods?labelSelector={selector}");
    let list: Value = serde_json::from_str(&api.get(&path)?).context("parse pod list")?;
    Ok(list["items"].as_array().cloned().unwrap_or_default())
}

fn match_labels(labels: &Value) -> String {
    labels
        .as_object()
        .map(|labels| {
            labels
                .iter()
                .filter_map(|(key, value)| Some(format!("{key}={}", value.as_str()?)))
                .collect::<Vec<_>>()
                .join(",")
        })
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selector_from_match_labels() {
        assert_eq!(
            match_labels(&json!({"app": "webapp", "tier": "web"})),
            "app=webapp,tier=web"
        );
        assert_eq!(match_labels(&json!(null)), "");
    }
}
