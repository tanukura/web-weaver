# Platform Endpoint: Oracle Cloud Infrastructure (OCI)

**Oracle Cloud Infrastructure (OCI)** is registered as a platform endpoint (`platform_endpoints.oci` in `registry/assets.json`, separate from client/owner assets) in `savage-web` to provision and manage Always Free compute instances, public IPv4 ingress points, and encrypted tunnel relays (WireGuard or SSH reverse tunnel).

## 1. Required OCI API Keys & Identifiers

- **Tenancy OCID (`OCI_TENANCY_OCID`)**: Profile menu → Tenancy (`ocid1.tenancy...`)
- **User OCID (`OCI_USER_OCID`)**: Profile menu → User settings (`ocid1.user...`)
- **Compartment OCID (`OCI_COMPARTMENT_OCID`)**: Identity & Security → Compartments (`ocid1.compartment...` or root tenancy OCID)
- **Region (`OCI_REGION`)**: Always Free home region (e.g., `us-ashburn-1`, `us-chicago-1`, `us-phoenix-1`)
- **API Key Fingerprint (`OCI_FINGERPRINT`)**: Colon-separated hex MD5 fingerprint shown after uploading your RSA public key under User settings → API keys
- **Private Key (`OCI_KEY_FILE` or `OCI_PRIVATE_KEY_PEM`)**: Local path to RSA >=2048-bit `.pem` file (or stored directly in the encrypted vault; never commit `.pem` files to Git)

## 2. Generate Keypair & Store Credentials

```powershell
# Generate 2048-bit RSA PEM keypair outside Git (~/.oci/oci_api_key.pem)
savage-web oci keygen

# Store credentials securely in OS Credential Manager / encrypted vault
savage-web keys set OCI_TENANCY_OCID
savage-web keys set OCI_USER_OCID
savage-web keys set OCI_COMPARTMENT_OCID
savage-web keys set OCI_REGION
savage-web keys set OCI_FINGERPRINT
savage-web keys set OCI_KEY_FILE
```

Alternatively, `savage-web` automatically falls back to reading `~/.oci/config` (non-secret OCIDs/region/fingerprint/key_file path) if present.

## 3. Verify & Plan Always Free Tunnel Relay

```powershell
savage-web oci status
savage-web oci verify
savage-web oci plan
```

Direct OCI Console Links:
- [OCI API Keys](https://cloud.oracle.com/identity/domains/my-profile/api-keys)
- [OCI Compute Instances](https://cloud.oracle.com/compute/instances)
- [OCI Tenancy Details](https://cloud.oracle.com/tenancy)
