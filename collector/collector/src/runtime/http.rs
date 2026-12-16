//! HTTP client for the collector, used to fetch metrics and send them to the API.

use std::{
    io::{self, ErrorKind, Read, Write},
    net::{TcpStream, ToSocketAddrs},
    sync::Arc,
    // time::Duration,
    time::{Duration, Instant},
};

use anyhow::{Context, anyhow, bail};
use rustls::{ClientConfig, ClientConnection, StreamOwned, pki_types::ServerName};

// TIMEOUT bounds the whole request, from connect to the last byte of the answer.
const TIMEOUT: Duration = Duration::from_secs(2);

pub struct Response {
    pub status: u16,
    pub body: String,
}

// Credentials hold what an https:// request needs, the trusted CA in the TLS config and a bearer token.
pub struct Credentials {
    pub tls: Arc<ClientConfig>,
    pub token: String,
}

pub fn get(url: &str, credentials: Option<&Credentials>) -> anyhow::Result<String> {
    ok(request("GET", url, None, credentials)?, url)
}

pub fn merge_patch(
    url: &str,
    body: &str,
    credentials: Option<&Credentials>,
) -> anyhow::Result<String> {
    let body = Some(("application/merge-patch+json", body));
    ok(request("PATCH", url, body, credentials)?, url)
}

fn ok(response: Response, url: &str) -> anyhow::Result<String> {
    if !(200..300).contains(&response.status) {
        bail!("{url}: HTTP {}: {}", response.status, response.body.trim());
    }
    Ok(response.body)
}

// request speaks HTTP/1.0, so the server closes the connection and never answers in chunks.
fn request(
    method: &str,
    url: &str,
    body: Option<(&str, &str)>,
    credentials: Option<&Credentials>,
) -> anyhow::Result<Response> {
    let deadline = Instant::now() + TIMEOUT;
    let target = split_url(url)?;
    let (host, path) = (target.host, target.path);
    let address = host
        .to_socket_addrs()
        .with_context(|| format!("resolve {host}"))?
        .next()
        .ok_or_else(|| anyhow!("no address for {host}"))?;
    let stream =
        TcpStream::connect_timeout(&address, TIMEOUT).with_context(|| format!("connect {host}"))?;
    let stream = Timed { stream, deadline };
    let mut message = format!("{method} {path} HTTP/1.0\r\nHost: {host}\r\n");
    if target.secure {
        let credentials =
            credentials.ok_or_else(|| anyhow!("{url}: https:// needs credentials"))?;
        message.push_str(&format!("Authorization: Bearer {}\r\n", credentials.token));
        push_body(&mut message, body);
        let connection = ClientConnection::new(credentials.tls.clone(), server_name(host)?)?;
        return exchange(StreamOwned::new(connection, stream), &message, url);
    }
    push_body(&mut message, body);
    exchange(stream, &message, url)
}

// push_body ends the headers, with the body after them when there is one.
fn push_body(message: &mut String, body: Option<(&str, &str)>) {
    if let Some((content_type, content)) = body {
        message.push_str(&format!(
            "Content-Type: {content_type}\r\nContent-Length: {}\r\n\r\n{content}",
            content.len()
        ));
    } else {
        message.push_str("\r\n");
    }
}

fn exchange(mut stream: impl Read + Write, message: &str, url: &str) -> anyhow::Result<Response> {
    stream
        .write_all(message.as_bytes())
        .and_then(|()| stream.flush())
        .with_context(|| format!("write {url}"))?;
    let mut raw = Vec::new();
    stream
        .read_to_end(&mut raw)
        .with_context(|| format!("read {url}"))?;
    parse_response(&String::from_utf8_lossy(&raw))
}

// Timed gives every read and write only the time left, since a socket timeout alone restarts with every byte.
struct Timed {
    stream: TcpStream,
    deadline: Instant,
}

impl Timed {
    fn left(&self) -> io::Result<Option<Duration>> {
        let left = self.deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            let message = format!("no complete answer within {TIMEOUT:?}");
            return Err(io::Error::new(ErrorKind::TimedOut, message));
        }
        Ok(Some(left))
    }
}

impl Read for Timed {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        self.stream.set_read_timeout(self.left()?)?;
        self.stream.read(buffer)
    }
}

impl Write for Timed {
    fn write(&mut self, buffer: &[u8]) -> io::Result<usize> {
        self.stream.set_write_timeout(self.left()?)?;
        self.stream.write(buffer)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.stream.flush()
    }
}

#[derive(Debug, PartialEq)]
struct Target<'a> {
    secure: bool,
    host: &'a str,
    path: &'a str,
}

// split_url keeps the port in host, which every caller gives.
fn split_url(url: &str) -> anyhow::Result<Target<'_>> {
    let (secure, rest) = if let Some(rest) = url.strip_prefix("https://") {
        (true, rest)
    } else if let Some(rest) = url.strip_prefix("http://") {
        (false, rest)
    } else {
        bail!("{url}: only http:// and https:// are supported");
    };
    let (host, path) = rest
        .find('/')
        .map_or((rest, "/"), |slash| rest.split_at(slash));
    Ok(Target { secure, host, path })
}

// server_name is the name the certificate must carry, the host without its port or IPv6 brackets.
fn server_name(host: &str) -> anyhow::Result<ServerName<'static>> {
    let name = host.rsplit_once(':').map_or(host, |(name, _)| name);
    let name = name.trim_start_matches('[').trim_end_matches(']');
    ServerName::try_from(name.to_string()).with_context(|| format!("server name {name}"))
}

fn parse_response(raw: &str) -> anyhow::Result<Response> {
    let (head, body) = raw
        .split_once("\r\n\r\n")
        .ok_or_else(|| anyhow!("response without header end"))?;
    let status = head
        .split_whitespace()
        .nth(1)
        .and_then(|code| code.parse().ok())
        .ok_or_else(|| anyhow!("unreadable status line"))?;
    Ok(Response {
        status,
        body: body.to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_scheme_host_and_path() {
        let target = |secure, host, path| Target { secure, host, path };
        assert_eq!(
            split_url("http://10.0.0.1:9464/metrics").unwrap(),
            target(false, "10.0.0.1:9464", "/metrics")
        );
        assert_eq!(
            split_url("http://127.0.0.1:8001").unwrap(),
            target(false, "127.0.0.1:8001", "/")
        );
        assert_eq!(
            split_url("https://10.43.0.1:443/api").unwrap(),
            target(true, "10.43.0.1:443", "/api")
        );
        assert!(split_url("ftp://10.0.0.1/").is_err());
    }

    #[test]
    fn server_name_drops_the_port_and_brackets() {
        for (host, name) in [
            ("10.43.0.1:443", "10.43.0.1"),
            ("[fd00::1]:443", "fd00::1"),
            ("kubernetes.default.svc:443", "kubernetes.default.svc"),
        ] {
            assert_eq!(server_name(host).unwrap().to_str(), name);
        }
    }

    #[test]
    fn https_without_credentials_sends_nothing() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("https://{}/", listener.local_addr().unwrap());
        let error = get(&url, None).unwrap_err().to_string();
        assert!(error.contains("needs credentials"), "{error}");
    }

    #[test]
    fn reads_status_and_body() {
        let response = parse_response("HTTP/1.0 404 Not Found\r\nA: b\r\n\r\nmissing").unwrap();
        assert_eq!(response.status, 404);
        assert_eq!(response.body, "missing");
        assert!(parse_response("garbage").is_err());
    }

    #[test]
    fn a_server_that_trickles_bytes_ends_within_the_timeout() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            for _ in 0..20 {
                if stream.write_all(b"H").is_err() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(300));
            }
        });
        let started = Instant::now();
        assert!(get(&format!("http://{address}/metrics"), None).is_err());
        assert!(started.elapsed() < TIMEOUT + Duration::from_millis(500));
    }
}
