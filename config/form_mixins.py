from django import forms


def _append_css_class(widget, new_class):
    existing = widget.attrs.get("class", "").strip()
    classes = existing.split() if existing else []
    if new_class not in classes:
        classes.append(new_class)
    widget.attrs["class"] = " ".join(classes)


class BootstrapFormMixin:
    """Apply Bootstrap widget classes consistently for all form fields."""

    bootstrap_excluded_fields = set()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_bootstrap_classes()

    def _apply_bootstrap_classes(self):
        for field_name, field in self.fields.items():
            if field_name in self.bootstrap_excluded_fields:
                continue

            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
                css_class = "form-check-input"
            elif isinstance(widget, forms.RadioSelect):
                css_class = "form-check-input"
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                css_class = "form-select"
            else:
                css_class = "form-control"

            _append_css_class(widget, css_class)
