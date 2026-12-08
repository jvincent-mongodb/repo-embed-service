{{/*
Chart name, truncated for label use.
*/}}
{{- define "repo-embed.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Fully qualified resource name: release name, suffixed with the chart name
only when the release doesn't already contain it.
*/}}
{{- define "repo-embed.fullname" -}}
{{- if contains .Chart.Name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "repo-embed.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{- end }}

{{/*
Common labels. Use with the root context.
*/}}
{{- define "repo-embed.labels" -}}
helm.sh/chart: {{ include "repo-embed.chart" . }}
app.kubernetes.io/name: {{ include "repo-embed.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}

{{/*
Selector labels for one component. Usage:
  include "repo-embed.selectorLabels" (dict "top" . "component" "chunker")
*/}}
{{- define "repo-embed.selectorLabels" -}}
app.kubernetes.io/name: {{ include "repo-embed.name" .top }}
app.kubernetes.io/instance: {{ .top.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end }}

{{/*
Image reference; tag defaults to the chart appVersion. Usage:
  include "repo-embed.image" (dict "top" . "image" .Values.chunker.image)
*/}}
{{- define "repo-embed.image" -}}
{{- printf "%s:%s" .image.repository (.image.tag | default .top.Chart.AppVersion) }}
{{- end }}

{{/*
Standard pod spec fragments: secret env, config volume + mount, and the
restricted security contexts (non-root uid 10001 as baked into the images,
privilege escalation off, all capabilities dropped — spec §10).
*/}}
{{- define "repo-embed.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{- define "repo-embed.containerSecurityContext" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: ["ALL"]
{{- end }}

{{- define "repo-embed.envFrom" -}}
envFrom:
  - secretRef:
      name: {{ .Values.existingSecret }}
{{- end }}

{{- define "repo-embed.configVolume" -}}
- name: config
  configMap:
    name: {{ include "repo-embed.fullname" . }}-config
{{- end }}

{{- define "repo-embed.configVolumeMount" -}}
- name: config
  mountPath: /config
  readOnly: true
{{- end }}

{{/*
Orchestrator pod spec, shared by the CronJob and the manual run-now hook Job
so the two can never drift (same image, security context, env, resources).
Caller controls indentation via nindent.
*/}}
{{- define "repo-embed.orchestratorPodSpec" -}}
restartPolicy: Never
securityContext:
  {{- include "repo-embed.podSecurityContext" . | nindent 2 }}
  fsGroup: 10001 # the work-dir PVC must be writable by the run user
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
containers:
  - name: orchestrator
    image: {{ include "repo-embed.image" (dict "top" . "image" .Values.orchestrator.image) }}
    imagePullPolicy: {{ .Values.orchestrator.image.pullPolicy }}
    securityContext:
      {{- include "repo-embed.containerSecurityContext" . | nindent 6 }}
    {{- include "repo-embed.envFrom" . | nindent 4 }}
    args: ["--config", "/config/indexing.yaml", "--work-dir", "/work"]
    volumeMounts:
      {{- include "repo-embed.configVolumeMount" . | nindent 6 }}
      - name: work
        mountPath: /work
    resources:
      {{- toYaml .Values.orchestrator.resources | nindent 6 }}
volumes:
  {{- include "repo-embed.configVolume" . | nindent 2 }}
  - name: work
    {{- if .Values.orchestrator.workDir.persist }}
    persistentVolumeClaim:
      claimName: {{ include "repo-embed.fullname" . }}-orchestrator-work
    {{- else }}
    emptyDir: {}
    {{- end }}
{{- end }}
