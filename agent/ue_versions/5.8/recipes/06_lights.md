# UE 5.8 — Свет: создать источник, яркость, цвет, радиус

Проверено тестом на UE 5.8.4 (ue_tests/pixie_live_tests.py). Скрипт целиком — одна отменяемая правка.

```python
eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
# Классы: unreal.PointLight, unreal.SpotLight, unreal.RectLight, unreal.DirectionalLight
light = eas.spawn_actor_from_class(unreal.PointLight, unreal.Vector(0, 0, 300), unreal.Rotator(0, 0, 0))
light.set_actor_label("Pixie_Light")
comp = light.light_component              # PointLightComponent
comp.set_intensity(8000.0)                # единицы: candela/lumen по настройке проекта
comp.set_light_color(unreal.LinearColor(1.0, 0.6, 0.3, 1.0))
comp.set_editor_property("attenuation_radius", 1500.0)
comp.set_editor_property("cast_shadows", True)
print(light.get_actor_label(), comp.intensity, comp.attenuation_radius)
```
