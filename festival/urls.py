from django.urls import path

from . import views, views_allowance, views_bands, views_build, views_runsheet, views_tasks

urlpatterns = [
    path("", views_tasks.home, name="festival_home"),
    # Taken
    path("taken/", views_tasks.tasks, name="festival_tasks"),
    path("taken/<int:task_id>/", views_tasks.task_detail, name="festival_task"),
    path("taken/<int:task_id>/aanpassen/", views_tasks.task_edit, name="festival_task_edit"),
    path("taken/<int:task_id>/status/", views_tasks.task_status, name="festival_task_status"),
    path("taken/<int:task_id>/verwijderen/", views_tasks.task_delete, name="festival_task_delete"),
    path("taken/<int:task_id>/stap/", views_tasks.subtask_add, name="festival_subtask_add"),
    path("taken/stap/<int:subtask_id>/", views_tasks.subtask_toggle, name="festival_subtask_toggle"),
    path("taken/stap/<int:subtask_id>/verwijderen/", views_tasks.subtask_delete, name="festival_subtask_delete"),
    path("taken/<int:task_id>/bijlage/", views_tasks.attachment_add, name="festival_attachment_add"),
    path("taken/bijlage/<int:attachment_id>/", views_tasks.attachment_file, name="festival_attachment"),
    path(
        "taken/bijlage/<int:attachment_id>/klein/",
        views_tasks.attachment_file,
        {"thumbnail": True},
        name="festival_attachment_thumb",
    ),
    path("taken/bijlage/<int:attachment_id>/verwijderen/", views_tasks.attachment_delete, name="festival_attachment_delete"),
    path("taken/<int:task_id>/reactie/", views_tasks.comment_add, name="festival_comment_add"),
    # Opbouwlijsten
    path("opbouw/", views_build.build_lists, name="festival_build_lists"),
    path("opbouw/<int:list_id>/", views_build.build_list_detail, name="festival_build_list"),
    path("opbouw/<int:list_id>/aanpassen/", views_build.build_list_edit, name="festival_build_list_edit"),
    path("opbouw/<int:list_id>/verwijderen/", views_build.build_list_delete, name="festival_build_list_delete"),
    path("opbouw/<int:list_id>/opnieuw/", views_build.build_list_reset, name="festival_build_list_reset"),
    path("opbouw/<int:list_id>/regel/", views_build.build_item_add, name="festival_build_item_add"),
    path("opbouw/regel/<int:item_id>/", views_build.build_item_toggle, name="festival_build_item_toggle"),
    path("opbouw/regel/<int:item_id>/verwijderen/", views_build.build_item_delete, name="festival_build_item_delete"),
    path("opbouw/<int:list_id>/bijlage/", views_build.build_attachment_add, name="festival_build_attachment_add"),
    path("opbouw/bijlage/<int:attachment_id>/", views_build.build_attachment_file, name="festival_build_attachment"),
    path(
        "opbouw/bijlage/<int:attachment_id>/klein/",
        views_build.build_attachment_file,
        {"thumbnail": True},
        name="festival_build_attachment_thumb",
    ),
    path("opbouw/bijlage/<int:attachment_id>/verwijderen/", views_build.build_attachment_delete, name="festival_build_attachment_delete"),
    # Bands en riders
    path("bands/", views_bands.acts, name="festival_acts"),
    path("bands/<int:act_id>/", views_bands.act_detail, name="festival_act"),
    path("bands/<int:act_id>/aanpassen/", views_bands.act_edit, name="festival_act_edit"),
    path("bands/<int:act_id>/verwijderen/", views_bands.act_delete, name="festival_act_delete"),
    path("bands/<int:act_id>/regel/", views_bands.rider_item_add, name="festival_rider_item_add"),
    path(
        "bands/regel/<int:item_id>/geregeld/",
        views_bands.rider_item_toggle,
        {"step": "geregeld"},
        name="festival_rider_item_arranged",
    ),
    path(
        "bands/regel/<int:item_id>/klaar/",
        views_bands.rider_item_toggle,
        {"step": "klaar"},
        name="festival_rider_item_ready",
    ),
    path("bands/regel/<int:item_id>/verwijderen/", views_bands.rider_item_delete, name="festival_rider_item_delete"),
    path("bands/<int:act_id>/bijlage/", views_bands.act_attachment_add, name="festival_act_attachment_add"),
    path("bands/bijlage/<int:attachment_id>/", views_bands.act_attachment_file, name="festival_act_attachment"),
    path(
        "bands/bijlage/<int:attachment_id>/klein/",
        views_bands.act_attachment_file,
        {"thumbnail": True},
        name="festival_act_attachment_thumb",
    ),
    path("bands/bijlage/<int:attachment_id>/verwijderen/", views_bands.act_attachment_delete, name="festival_act_attachment_delete"),
    # Draaiboek
    path("draaiboek/", views_runsheet.runsheet, name="festival_runsheet"),
    path("draaiboek/<int:item_id>/aanpassen/", views_runsheet.run_item_edit, name="festival_run_item_edit"),
    path("draaiboek/<int:item_id>/gedaan/", views_runsheet.run_item_toggle, name="festival_run_item_toggle"),
    path("draaiboek/<int:item_id>/verwijderen/", views_runsheet.run_item_delete, name="festival_run_item_delete"),
    path("draaiboek/dag/<int:day_id>/overnemen/", views_runsheet.run_copy, name="festival_run_copy"),
    # Besluiten
    path("besluiten/", views.decisions, name="festival_decisions"),
    path("besluiten/<int:decision_id>/", views.decision_edit, name="festival_decision_edit"),
    path("besluiten/<int:decision_id>/verwijderen/", views.decision_delete, name="festival_decision_delete"),
    # Inrichting
    path("inrichting/", views.setup, name="festival_setup"),
    path("inrichting/vergoedingen/", views_allowance.allowance_page, name="festival_allowance"),
    path("inrichting/editie/<int:edition_id>/", views.edition_edit, name="festival_edition_edit"),
    path("inrichting/dag/<int:day_id>/", views.day_edit, name="festival_day_edit"),
    path("inrichting/dag/<int:day_id>/verwijderen/", views.day_delete, name="festival_day_delete"),
    path("inrichting/categorie/<int:category_id>/", views.category_edit, name="festival_category_edit"),
]
