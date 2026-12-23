"""Fail closed on unsafe pilot settings. Does not print secrets."""
from pathlib import Path
import re
import sys

def validate(path):
    settings={}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.lstrip().startswith('#'): continue
        key,sep,val=line.partition('=')
        if not sep: raise ValueError("Invalid environment-file line")
        settings[key.strip()]=val.strip()
    for key in ('POSTGRES_PASSWORD','NEO4J_PASSWORD','AUTH_SECRET'):
        if not re.fullmatch(r'[a-fA-F0-9]{32,128}',settings.get(key,'')):
            raise ValueError(f"{key} must be a long random hex string; use bootstrap-config.sh")
    if len(set(settings[k] for k in ('POSTGRES_PASSWORD','NEO4J_PASSWORD','AUTH_SECRET'))) != 3:
        raise ValueError("Generate three distinct secrets")
    host=settings.get('SITE_HOST','')
    if not re.fullmatch(r'(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}',host):
        raise ValueError("SITE_HOST must be a real DNS hostname without scheme, path or port")
    if int(settings.get('PILOT_MAX_RETRIES','2')) < 0:
        raise ValueError("PILOT_MAX_RETRIES must be nonnegative")
    if int(settings.get('PILOT_DAILY_TURN_LIMIT','0')) <= 0:
        raise ValueError("Online pilot requires a positive shared daily turn cap")
    for comp in ('ANALYZER','TUTOR'):
        provider=(settings.get(comp+'_PROVIDER') or settings.get('LLM_PROVIDER','gemini')).lower()
        if provider not in ('gemini','openai','anthropic'):
            raise ValueError(f"Unknown {comp} provider")
        if not settings.get(provider.upper()+'_API_KEY') or not (settings.get(comp+'_MODEL') or settings.get(provider.upper()+'_MODEL')):
            raise ValueError(f"Set a key and model for {comp} ({provider})")
    if settings.get('PILOT_PUBLIC_LIMIT','10') != '10':
        raise ValueError("This release is configured for a ten-question standard allowance")
    return host

if __name__=='__main__':
    try:
        print(validate(sys.argv[1]))
    except (ValueError, OSError, KeyError) as e:
        raise SystemExit(f"Invalid deployment settings: {e}")
