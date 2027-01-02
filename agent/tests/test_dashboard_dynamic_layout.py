import _boot
from unittest.mock import Mock, patch
import app_shell as app


def test_brain_field_ellipsizes_only_rendered_text_and_restores_on_resize():
    value='vendor/very-long-verified-model-name-with-unchanged-id'
    widget=Mock()
    widget.winfo_exists.return_value=True
    widget.winfo_width.return_value=210
    widget._get_widget_scaling.return_value=1
    widget._text_label.cget.side_effect=lambda key: 'Segoe UI' if key=='font' else value
    widget.after_idle.side_effect=lambda f:f()
    font=Mock();font.measure.side_effect=lambda text:len(text)*10
    with patch('tkinter.font.Font',return_value=font), patch('tkinter.Misc.bind') as bind, patch.object(app.theme,'Tooltip') as tooltip:
        app.Dashboard._fit_brain_field(widget, lambda:value, picker=True)
        short=widget._text_label.configure.call_args.kwargs['text']
        assert short.endswith('\u2026') and font.measure(short)<=168
        assert tooltip.call_args.args[1]()==value
        widget.winfo_width.return_value=1000
        widget._text_label.cget.side_effect=lambda key:'Segoe UI' if key=='font' else short
        bind.call_args_list[0].args[2]()
        assert widget._text_label.configure.call_args.kwargs['text']==value
        assert not widget.configure.called  # no change to stored picker value


def test_brain_option_menu_actual_value_and_choice_callback_are_not_truncated():
    widget=Mock(); variable=Mock(); value='A long but verified reasoning variant'
    widget.get.return_value=value
    widget.winfo_exists.return_value=True
    widget.winfo_width.return_value=190
    widget._get_widget_scaling.return_value=1
    widget._text_label.cget.side_effect=lambda key:'Segoe UI' if key=='font' else value
    widget.after_idle.side_effect=lambda f:f()
    font=Mock();font.measure.side_effect=lambda text:len(text)*10
    with patch('tkinter.font.Font',return_value=font), patch('tkinter.Misc.bind'), patch.object(app.theme,'Tooltip'):
        app.Dashboard._fit_brain_field(widget,widget.get,variable=variable)
        short=widget._text_label.configure.call_args.kwargs['text']
        assert short.endswith('\u2026') and font.measure(short)<=133
        assert widget.get()==value
        assert not widget.set.called and not variable.set.called
        assert variable.trace_add.called
