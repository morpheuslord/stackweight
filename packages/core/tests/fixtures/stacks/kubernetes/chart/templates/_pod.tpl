{{/* One container of a service. Takes a dict with root, name and service. */}}
{{- define "store.container" -}}
{{- $root := .root -}}
{{- $full := include "names.full" $root -}}
{{- $cpu := .service.cpu | default $root.Values.defaults.resources.cpu | int -}}
{{- $memory := .service.memory | default $root.Values.defaults.resources.memory | int -}}
- name: {{ .name }}
  image: "{{ $root.Values.global.registry }}/{{ .name }}:{{ $root.Values.image.tag | default $root.Chart.AppVersion }}"
  imagePullPolicy: {{ $root.Values.image.pullPolicy }}
  ports:
    - containerPort: {{ .service.port }}
  envFrom:
    - configMapRef:
        name: {{ $full }}
  {{- if or .service.calls .service.env }}
  env:
    {{- range .service.calls }}
    {{- $target := index $root.Values.services . }}
    - name: {{ upper . }}_ADDR
      value: {{ printf "%s-%s:%d" $full . (int $target.port) | quote }}
    {{- end }}
    {{- range $key, $value := .service.env }}
    - name: {{ $key }}
      value: {{ tpl $value $root | quote }}
    {{- end }}
  {{- end }}
  resources:
    requests:
      cpu: {{ $cpu }}m
      memory: {{ $memory }}Mi
    limits:
      cpu: {{ mul $cpu 2 }}m
      memory: {{ mul $memory 2 }}Mi
{{- end -}}
