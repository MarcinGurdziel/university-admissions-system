from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('admissions', '0012_notification_destinations_and_support')]

    operations = [
        migrations.AddField(
            model_name='user',
            name='theme',
            field=models.CharField(choices=[('light', 'Jasny'), ('dark', 'Ciemny')], default='light', max_length=5),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.CheckConstraint(condition=models.Q(theme__in=('light', 'dark')), name='user_theme_option'),
        ),
    ]
