import requests
from bs4 import BeautifulSoup
import urllib.request
import urllib.parse
import hashlib
import os
import sys

# ==========================================
# CONFIGURATION
# ==========================================
URL = "https://candidate.ins-cameroun.cm/candidater/liste-offre"
# Les identifiants seront cachés dans les secrets GitHub, 
# on les récupère depuis les variables d'environnement
TOKEN = os.environ.get('TELEGRAM_TOKEN')
CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID')

def envoyer_telegram(message):
    if not TOKEN or not CHAT_ID:
        print("Erreur : Token ou Chat ID manquant.")
        return
        
    texte = urllib.parse.quote(message)
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage?chat_id={CHAT_ID}&text={texte}&parse_mode=Markdown"
    try:
        urllib.request.urlopen(url)
        print("✅ Notification Telegram envoyée !")
    except Exception as e:
        print(f"❌ Erreur Telegram : {e}")

def verifier():
    print("Connexion au site...")
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    try:
        r = requests.get(URL, headers=headers, timeout=30)
        print(f"Code HTTP : {r.status_code} - Taille : {len(r.text)} octets")
        
        soup = BeautifulSoup(r.text, 'html.parser')
        
        # --- EXTRACTION DES OFFRES ---
        # On cherche les cartes d'offres (basé sur l'inspection précédente)
        offres = []
        for titre in soup.find_all(class_='card-title'):
            texte = titre.text.strip()
            if texte:
                offres.append(texte)
                
        # Si on ne trouve rien, on tente de trouver les liens
        if not offres:
            for lien in soup.find_all('a', href=True):
                if '/candidater/detail' in lien['href']:
                    offres.append(lien.text.strip())

        if not offres:
            print("⚠️ Aucune offre trouvée. Le site a peut-être changé de structure.")
            return
            
        # On crée une empreinte unique basée sur les titres des offres
        contenu_offres = "".join(offres)
        nouveau_hash = hashlib.md5(contenu_offres.encode()).hexdigest()
        
        fichier_hash = "dernier_hash.txt"
        ancien_hash = ""
        
        if os.path.exists(fichier_hash):
            with open(fichier_hash, 'r') as f:
                ancien_hash = f.read().strip()
                
        if nouveau_hash != ancien_hash:
            print("🔥 CHANGEMENT DÉTECTÉ dans les offres !")
            with open(fichier_hash, 'w') as f:
                f.write(nouveau_hash)
                
            message = "🚨 *Nouvelle offre sur le site de l'INS !*\n\n"
            message += "Cliquez ici pour voir :\n"
            message += f"[Liste des offres]({URL})"
            envoyer_telegram(message)
        else:
            print("✅ Aucun changement dans les offres.")
            
    except Exception as e:
        print(f"❌ Erreur : {e}")
        sys.exit(1)

if __name__ == "__main__":
    verifier()
