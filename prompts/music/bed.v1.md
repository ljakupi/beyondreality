---
inputs:
  - title
  - level
output_schema: music
model_role: generator
---
Instrumental underscore for a science documentary titled "{{ title }}". Cinematic and full of
wonder: slow evolving synth pads, soft sustained strings and a gentle low pulse, around 70 BPM.
It plays under a narrator's voice the whole time, so keep it understated and leave the
midrange clear: no vocals, no lead melody, no drums, no sudden drops, builds or stops.
{% if level == "softer" %}
Mix it softer than before: a quiet, gentle bed with soft dynamics and no loud peaks.
{% elif level == "louder" %}
Make it fuller than before: present and clearly audible all the way through, with no near-silent
passages.
{% else %}
Hold a steady, moderate level from start to finish.
{% endif %}
