//! The Kubernetes API, reached directly from a pod with its service account, or through `kubectl proxy` elsewhere.

use std::{
    fs,
    path::{Path, PathBuf},
    sync::Arc,
};

use anyhow::{Context, bail};
use rustls::{
    ClientConfig, RootCertStore,
    crypto::aws_lc_rs,
    pki_types::{CertificateDer, pem::PemObject},
};

use super::http::{self, Credentials};

const HOST_ENV: &str = "KUBERNETES_SERVICE_HOST";
const PORT_ENV: &str = "KUBERNETES_SERVICE_PORT";
const ACCOUNT_DIR: &str = "/var/run/secrets/kubernetes.io/serviceaccount";
const PROXY: &str = "http://127.0.0.1:8001";

pub struct Api {
    address: String,
    account: Option<Account>,
}

// Account is a pod's service account, its CA read once and its token on every request.
struct Account {
    tls: Arc<ClientConfig>,
    token: PathBuf,
}

impl Api {
    // connect prefers the address it is given, then the pod's service account, then `kubectl proxy`.
    pub fn connect(address: Option<&str>) -> anyhow::Result<Self> {
        let service = std::env::var(HOST_ENV)
            .ok()
            .zip(std::env::var(PORT_ENV).ok());
        match (address, service) {
            (Some(address), _) => Ok(Self::plain(address)),
            (None, Some((host, port))) => Ok(Self {
                address: service_address(&host, &port),
                account: Some(Account::read(Path::new(ACCOUNT_DIR))?),
            }),
            (None, None) => Ok(Self::plain(PROXY)),
        }
    }

    fn plain(address: &str) -> Self {
        Self {
            address: address.trim_end_matches('/').to_string(),
            account: None,
        }
    }

    pub fn address(&self) -> &str {
        &self.address
    }

    pub fn get(&self, path: &str) -> anyhow::Result<String> {
        let url = format!("{}{path}", self.address);
        http::get(&url, self.credentials()?.as_ref())
    }

    pub fn merge_patch(&self, path: &str, body: &str) -> anyhow::Result<String> {
        let url = format!("{}{path}", self.address);
        http::merge_patch(&url, body, self.credentials()?.as_ref())
    }

    // credentials reads the token again for each request, since the kubelet replaces it before it expires.
    fn credentials(&self) -> anyhow::Result<Option<Credentials>> {
        let Some(account) = &self.account else {
            return Ok(None);
        };
        let token = fs::read_to_string(&account.token)
            .with_context(|| format!("read {}", account.token.display()))?;
        Ok(Some(Credentials {
            tls: account.tls.clone(),
            token: token.trim().to_string(),
        }))
    }
}

impl Account {
    fn read(dir: &Path) -> anyhow::Result<Self> {
        let ca = dir.join("ca.crt");
        let mut roots = RootCertStore::empty();
        for certificate in CertificateDer::pem_file_iter(&ca)
            .with_context(|| format!("read {}, is the service account mounted", ca.display()))?
        {
            roots.add(certificate.with_context(|| format!("parse {}", ca.display()))?)?;
        }
        if roots.is_empty() {
            bail!("{} holds no certificate", ca.display());
        }
        let tls = ClientConfig::builder_with_provider(Arc::new(aws_lc_rs::default_provider()))
            .with_safe_default_protocol_versions()?
            .with_root_certificates(roots)
            .with_no_client_auth();
        Ok(Self {
            tls: Arc::new(tls),
            token: dir.join("token"),
        })
    }
}

// service_address puts an IPv6 host in brackets.
fn service_address(host: &str, port: &str) -> String {
    if host.contains(':') {
        format!("https://[{host}]:{port}")
    } else {
        format!("https://{host}:{port}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn service_addresses_carry_the_port_and_ipv6_brackets() {
        assert_eq!(service_address("10.43.0.1", "443"), "https://10.43.0.1:443");
        assert_eq!(service_address("fd00::1", "443"), "https://[fd00::1]:443");
    }

    #[test]
    fn a_given_address_needs_no_service_account() {
        let api = Api::connect(Some("http://127.0.0.1:9000/")).unwrap();
        assert_eq!(api.address(), "http://127.0.0.1:9000");
        assert!(api.credentials().unwrap().is_none());
    }

    #[test]
    fn an_account_without_a_certificate_is_refused() {
        let dir = std::env::temp_dir().join(format!("croft-account-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        assert!(Account::read(&dir).is_err());
        fs::write(dir.join("ca.crt"), "").unwrap();
        assert!(Account::read(&dir).is_err());
        fs::remove_dir_all(&dir).unwrap();
    }
}
