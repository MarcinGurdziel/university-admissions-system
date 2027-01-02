"""Mapa adresów URL portalu webowego Rekrutacji PK.

Łączy ścieżki widoczne w przeglądarce z odpowiednimi funkcjami widoków: częścią publiczną
i logowaniem, panelem kandydata, panelem komisji rekrutacyjnej, czatem wsparcia,
synchronizacją w tle oraz bezpiecznym pobieraniem prywatnych dokumentów.
"""
from django.urls import path
from . import views_candidate, views_commission, views_files, views_public, views_support, views_sync

urlpatterns = [
    # Widoki publiczne i uwierzytelnianie
    path('', views_public.home, name='web-home'),
    path('edycja', views_public.switch_edition, name='web-edition'),
    path('logowanie', views_public.login_view, name='web-login'),
    path('rejestracja', views_public.register_view, name='web-register'),
    path('odzyskiwanie', views_public.recover_view, name='web-recover'),
    path('wyloguj', views_public.logout_view, name='web-logout'),
    path('bezpieczenstwo', views_public.security_view, name='web-security'),
    path('wyglad', views_public.theme_view, name='web-theme'),
    path('odkryj', views_public.discover_view, name='web-discover'),
    path('kierunki', views_public.catalog_view, name='web-catalog'),
    path('kierunki/<int:offer_id>', views_public.offer_detail_view, name='web-offer-detail'),
    path('zycie-na-pk', views_public.campus_view, name='web-campus'),
    path('wykladowcy', views_public.lecturers_view, name='web-lecturers'),
    path('krakow', views_public.krakow_view, name='web-krakow'),
    path('progi', views_public.thresholds_view, name='web-thresholds'),
    path('harmonogram', views_public.timeline_view, name='web-timeline'),
    path('faq', views_support.faq_view, name='web-faq'),
    path('faq/wiadomosci', views_support.candidate_thread, name='web-candidate-thread'),
    path('sync', views_sync.sync_view, name='web-sync'),

    # Panel kandydata
    path('pulpit', views_candidate.dashboard_view, name='web-candidate-dashboard'),
    path('profil', views_candidate.profile_view, name='web-candidate-profile'),
    path('profil/zdjecie', views_candidate.upload_profile_photo_view, name='web-profile-photo'),
    path('profil/dokument', views_candidate.upload_profile_document_view, name='web-profile-document'),
    path('zgloszenia', views_candidate.applications_view, name='web-candidate-apps'),
    path('zgloszenia/utworz/<int:offer_id>', views_candidate.create_application_view, name='web-app-create'),
    path('zgloszenia/<int:app_id>', views_candidate.application_detail_view, name='web-app-detail'),
    path('zgloszenia/<int:app_id>/legitymacja', views_candidate.student_card_view, name='web-student-card'),
    path('akademiki', views_candidate.housing_view, name='web-candidate-housing'),
    path('powiadomienia', views_candidate.notifications_view, name='web-candidate-notifications'),

    # Panel komisji rekrutacyjnej
    path('komisja/pulpit', views_commission.dashboard_view, name='web-commission-dashboard'),
    path('komisja/weryfikacja', views_commission.review_queue_view, name='web-commission-review'),
    path('komisja/weryfikacja/<int:app_id>', views_commission.application_review_view, name='web-commission-app'),
    path('komisja/zbiorczo', views_commission.batch_view, name='web-commission-batch'),
    path('komisja/kierunki', views_commission.offers_view, name='web-commission-offers'),
    path('komisja/kierunki/nowa', views_commission.create_offer_view, name='web-commission-offer-new'),
    path('komisja/kierunki/<int:offer_id>/edytuj', views_commission.edit_offer_view, name='web-commission-offer-edit'),
    path('komisja/kierunki/<int:offer_id>/publikuj', views_commission.publish_offer_view, name='web-commission-publish'),
    path('komisja/kierunki/<int:offer_id>/publikacje', views_commission.publications_view, name='web-commission-publications'),
    path('komisja/ranking', views_commission.ranking_list_view, name='web-commission-ranking'),
    path('komisja/ranking/<int:offer_id>', views_commission.ranking_live_view, name='web-commission-ranking-live'),
    path('komisja/korekta/<int:app_id>', views_commission.correction_view, name='web-commission-correction'),
    path('komisja/akademiki', views_commission.housing_stats_view, name='web-commission-housing'),
    path('komisja/kierunki/<int:offer_id>/przyjeci.csv', views_files.commission_export_csv, name='web-commission-csv'),
    path('komisja/eksport-csv', views_files.commission_export_csv),
    path('komisja/rozmowy', views_support.commission_support, name='web-commission-support'),
    path('komisja/rozmowy/lista', views_support.commission_threads, name='web-commission-support-list'),
    path('komisja/rozmowy/<int:candidate_id>', views_support.commission_support, name='web-commission-support-thread'),
    path('komisja/rozmowy/<int:candidate_id>/wiadomosci', views_support.commission_messages, name='web-commission-support-messages'),

    # Uwierzytelnione pliki prywatne
    path('pliki/zdjecie/<int:photo_id>', views_files.profile_photo_file, name='web-file-photo'),
    path('pliki/profil/<int:document_id>', views_files.profile_document_file, name='web-file-profile-doc'),
    path('pliki/dokument/<int:document_id>', views_files.application_document_file, name='web-file-app-doc'),
]
