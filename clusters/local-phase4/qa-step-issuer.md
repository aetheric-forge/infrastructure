# QA RabbitMQ issuance

Hermes uses a separate Step JWK provisioner for rabbitmq-server-tls. The
controller and StepIssuer are bootstrapped separately from make create universe.
Keep ~/.config/forge-local-v2/qa-rabbitmq.jwk.json (public JWK and encrypted
private key) and qa-rabbitmq.password (generated unlock secret) private and
backed up outside Git. Together they allow signing requests. Without the JWK
file the QA renderer reverts to pending mode and omits this provisioner.
Check the plan before applying any CA changes.

## Restore on the verified QA cluster

Use the Hermes QA Python environment and the pinned Smallstep chart in
~/.cache/forge/charts. From clusters/local-phase4, with the step-issuer and
rabbitmq namespaces present, run the following to restore the controller.
Skip secret creation if already present.

```bash
set -eo pipefail
qa_kubectl() { kubectl --context k3d-aetheric-qa "$@"; }
test "$(qa_kubectl get ns kube-system -o jsonpath='{.metadata.uid}')" = 52d6732c-64bc-49e1-ae06-6682fdc50ecd
cfg="$HOME/.config/forge-local-v2"
qa_kubectl -n step-issuer create secret generic rabbitmq-step-password --from-file=password="$cfg/qa-rabbitmq.password"
python qa_step_controller.py | qa_kubectl apply -f -
```

Restore the Step CA stage with the JWK file in place and verify forge-local-v2
is Ready. In the same shell restore the issuer before applying certificates.

```bash
kid=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["key"]["kid"])' "$cfg/qa-rabbitmq.jwk.json")
bundle=$(qa_kubectl get clusterissuer forge-local-v2 -o jsonpath='{.spec.acme.caBundle}')
qa_kubectl apply -f - <<YAML
apiVersion: certmanager.step.sm/v1beta1
kind: StepIssuer
metadata:
  name: rabbitmq-step
  namespace: rabbitmq
spec:
  url: https://step-ca.step-ca.svc.cluster.local
  caBundle: $bundle
  provisioner:
    name: rabbitmq-step
    kid: $kid
    passwordFile: /run/jwk/password
YAML
qa_kubectl -n rabbitmq wait stepissuer/rabbitmq-step --for=condition=Ready --timeout=90s
```

Use the restricted renderer for upgrades. The upstream chart grants global
Secret access. The QA controller only mounts its own password. Limit who can
create or edit StepIssuer and StepClusterIssuer objects because they can
reference files or environment variables in that controller.
