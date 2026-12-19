#!/usr/bin/env python
import os
import sys
import django
from django.core.management import call_command

if __name__ == '__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    django.setup()
    call_command('init_ai_staffing', seed_expert=True)
