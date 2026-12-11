# Mode serveur (Raspberry Pi, NAS, Linux, vieux Mac)

Le mode serveur fait tourner Frame Playlists sur une machine toujours allumée. Tu ouvres l'interface depuis
n'importe quel appareil de ton réseau, et le serveur peut envoyer une playlist sur la télé à heure fixe.

L'app Mac et le serveur sont le même logiciel : sur Mac tu installes le `.pkg`, ailleurs tu installes la
commande `frame-art`.

## Installer

Il faut [uv](https://docs.astral.sh/uv/) (qui installe aussi Python). Sur un Raspberry Pi OS ou un Linux récent :

```bash
uv tool install git+https://github.com/Tibserre/FramePlaylists
```

```bash
frame-art serve
```

Au premier lancement, le serveur affiche **une seule fois** un mot de passe et l'adresse à ouvrir, par exemple
`http://192.168.1.50:8765`. Note le mot de passe. S'il est perdu : `frame-art serve --reset-password`.

Connecte ensuite la télé depuis l'interface (voyant en bas), comme sur Mac. La machine doit être sur le même
réseau que la télé.

## Programmation

Dans l'interface servie, « Programmation » (dans la barre latérale) donne à chaque playlist sa période de l'année :
« Hiver » du 1er décembre au 28 février, « Saint-Valentin » le 14 février… Les périodes reviennent tous les ans.
L'écran ressemble à une table de montage : en haut, l'aperçu de ce que la télé montrera et tes playlists ; en bas, la timeline.

- **Ajouter** : glisse une playlist sur la timeline (ou double-clique dessus) : elle se pose pour un mois, à déplacer et à étirer ensuite.
  L'aimant colle ses bords aux mois et aux autres périodes.
- **Lignes** : plusieurs périodes peuvent se suivre sur une même ligne, sans se chevaucher. La ligne du dessus passe devant :
  place « Saint-Valentin » au-dessus de « Hiver » : le 14 février elle le remplace, et le 15 l'hiver revient.
  La bande sous la règle montre ce qui passera vraiment à l'écran.
- **Aperçu** : glisse la tête de lecture (le trait rouge) pour voir ce que la télé montrera ce jour-là.
- **Annuler** : Cmd/Ctrl + Z, rétablir avec Maj.
- **Réglages** : chaque période a son ordre (aléatoire ou non) et son rythme de changement ; la même playlist peut passer dans l'ordre en janvier et en aléatoire toutes les 15 minutes en février.
- **Envoi** : le serveur envoie la playlist quand sa période commence. Télé éteinte : il réessaie toutes les
  10 minutes. Le mode Art suffit.
- **Envoi à la main** : si tu envoies toi-même une autre playlist, le serveur ne la défait pas ; il ne reprend
  la main qu'au prochain changement de période.
- **Hors période** : la télé garde ce qu'elle affiche.

Un envoi programmé ne supprime jamais de la télé des photos que l'app ne gère pas : dans ce cas il s'arrête
et te demande d'envoyer une fois la playlist à la main.

## Démarrage automatique (systemd)

`/etc/systemd/system/frame-playlists.service`, en remplaçant `pi` par ton utilisateur :

```ini
[Unit]
Description=Frame Playlists
After=network-online.target
Wants=network-online.target

[Service]
User=pi
ExecStart=/home/pi/.local/bin/frame-art serve
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/home/pi/.config/frame-art /home/pi/.local/share/FramePlaylists /home/pi/.cache/FramePlaylists
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now frame-playlists
```

Lance `frame-art serve` une fois à la main avant, pour lire le mot de passe (ou cherche-le avec
`journalctl -u frame-playlists`).

## Sécurité

Ce que fait le serveur :

- Il n'écoute que sur une adresse du réseau local et refuse les clients qui n'en viennent pas. Il refuse de
  démarrer sur une adresse publique.
- Mot de passe obligatoire, aléatoire, stocké haché (scrypt). Cinq erreurs bloquent l'adresse un quart d'heure.
- Session par cookie `HttpOnly`, `SameSite=Strict`, valable 30 jours ; « Se déconnecter » la supprime.
- Il vérifie l'en-tête `Host` (contre le DNS rebinding), l'`Origin`, et exige un en-tête propre à l'app :
  un site web ouvert dans ton navigateur ne peut pas piloter le serveur.
- Seule une liste fermée de fonctions est appelable. Rien n'est lu avant connexion ; les envois sont limités à 64 Mo pour une photo, 64 Ko sinon.
- Connexions simultanées plafonnées (32 au total, 8 par appareil), fermées après 15 secondes de silence. Un appareil malveillant déjà sur ton réseau peut quand même gêner le serveur ; il ne peut pas y entrer.
- Les secrets (jeton de la télé, clés, mot de passe haché) sont dans `~/.config/frame-art`, lisibles par toi seul.
- Aucune dépendance ajoutée : le serveur n'utilise que la bibliothèque standard de Python.

Ce qu'il ne fait pas, à savoir :

- **Sans certificat, le trafic est en HTTP.** Quelqu'un qui écoute ton réseau peut lire le mot de passe.
  Sur un réseau domestique c'est le risque habituel des interfaces de box ou d'imprimante. Pour chiffrer :
  `frame-art serve --cert cert.pem --key key.pem`.
- **Ne l'expose pas à Internet** (pas de redirection de port sur la box). Pour y accéder de l'extérieur,
  passe par un VPN vers ton réseau.
- Si tu joins le serveur par un nom (ex. `frame.maison`), déclare-le : `--allow-host frame.maison`.
- La découverte de la télé utilise SSDP. Si ton réseau le filtre, saisis l'adresse IP de la télé dans l'interface.

Options : `--bind IP`, `--port 8765`, `--cert`, `--key`, `--allow-host NOM`, `--reset-password`.
