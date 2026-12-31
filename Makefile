export ROOT_DIR := $(CURDIR)
export SCRIPTS_DIR := $(ROOT_DIR)/scripts
FOUNDATION_DIR := $(SCRIPTS_DIR)/pulumi/foundation
CLUSTER_DIR := $(SCRIPTS_DIR)/pulumi/cluster

STAGES := foundation wireguard cluster platform step-ca verify

.PHONY: plan plan-universe create destroy configure wireguard create-universe destroy-universe \
	create-platform-services debug-cluster $(addprefix create-,$(STAGES)) $(addprefix create-from-,$(STAGES))

destroy:
	@$(MAKE) destroy-$(word 2,$(MAKECMDGOALS))

# `make create <stage>` runs one stage of scripts/create.sh;
# `make create from-<stage>` runs that stage and everything after it.
create:
	@$(MAKE) create-$(word 2,$(MAKECMDGOALS))

%:
	@:

configure:
	@python3 -B clusters/local-phase4/configure.py

plan:
	@test "$(word 2,$(MAKECMDGOALS))" = universe || { echo "Use make plan universe"; exit 2; }
	@$(MAKE) plan-universe

plan-universe:
	@python3 -B clusters/local-phase4/universe.py plan

create-universe:
	@python3 -B clusters/local-phase4/universe.py create

$(addprefix create-,$(STAGES)): create-%:
	./scripts/create.sh --only $*

$(addprefix create-from-,$(STAGES)): create-from-%:
	./scripts/create.sh --from $*

create-platform-services:
	./scripts/create.sh --platform-services

wireguard: create-wireguard

debug-cluster:
	./scripts/debug-cluster.sh

destroy-universe:
	./scripts/destroy.sh

# Arguments are passed through the environment, never interpolated into shell code.
.PHONY: profile-save profile-amend profile-show profile-render profile-check
profile-save profile-amend:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" save --input "$$PROFILE" $(if $(filter profile-amend,$@),--amend)
profile-show profile-render profile-check:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" $(@:profile-%=%)

.PHONY: storage-template storage-new storage-retained hermes-step-template
hermes-step-template:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" storage template step-ca --hermes-step
storage-template:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" storage template "$$WORKLOAD"
storage-new storage-retained:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" storage $(@:storage-%=%) "$$WORKLOAD" --mount "$$NFS_MOUNT"

.PHONY: platform-render
platform-render:
	@./scripts/configure.sh --environment "$$ENVIRONMENT" --context "$$CONTEXT" platform render --cache "$$PLATFORM_CACHE"
