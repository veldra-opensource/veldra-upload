## Veldra Upload 2.5.10

- Corrige l’envoi vers qBittorrent 5.2 et 5.3. Veldra Upload accepte les nouvelles réponses de l’API Web, tout en restant compatible avec les versions précédentes.
- Quand qBittorrent refuse la connexion ou le torrent, le message précis s’affiche à la place d’« Ajout non confirmé ».

## Veldra Upload 2.5.9

- Corrige la connexion aux versions récentes de ruTorrent. Veldra Upload confirme l’identité du client en lisant sa liste de torrents avant l’envoi.

## Veldra Upload 2.5.8

- Le mode simplifié affiche **Déconnecter la seedbox** quand une connexion est active. Vous pouvez ensuite vous reconnecter depuis le même écran.

## Veldra Upload 2.5.7

- Le bilan distingue les doublons du compte des nouveaux dépôts et affiche la fiche existante.
- La grille de préparation signale les places déjà occupées par une version en ligne ou en attente. Un refus de place laisse le lot continuer.
- L’analyse guidée peut ajouter le marqueur Dolby Vision (DV) au titre proposé lorsque la piste vidéo le confirme.

## Veldra Upload 2.5.6

- Les titres de packs reprennent la saison lorsqu’une seule saison est identifiable dans les chemins des vidéos, y compris pour un pack en cours.
- Le titre proposé écrit `HEVC` en majuscules et conserve le groupe de release lorsqu’il précède un titre alternatif entre parenthèses, par exemple `- QTZ (I Am Legend)`.
- Le mode guidé réutilise le choix du titre effectué à l’étape Préparer. Le titre d’origine est conservé lorsque la proposition est identique.
- Une option permet de créer un seul torrent pour tout un dossier, saisons incluses.
- Le journal et le CSV distinguent une fiche TMDB introuvable, une fiche associée avec zéro image et un dépôt dont le site ne renvoie aucun statut TMDB.

## Veldra Upload 2.5.5

- La relance après une mise à jour autonome ouvre une nouvelle session PyInstaller et corrige l’erreur `_PYI_APPLICATION_HOME_DIR` sur Windows.
- Le paquet Windows de démarrage rapide indique désormais de télécharger et d’extraire le ZIP complet depuis GitHub. Son exécutable et ses fichiers restent associés.
- Le contrôle de publication Windows relance le bureau depuis le ZIP extrait et depuis l’exécutable autonome.

## Veldra Upload 2.5.4

### Mode guidé et dossiers NAS

- Ouvrez un fichier ou un dossier, créez les torrents et relisez la sélection dans le même parcours. Les champs obligatoires à compléter sont nommés explicitement. Le rapport technique NFO reste facultatif.
- Les torrents illisibles, vides ou déjà traités sont regroupés dans un bilan repliable avec leur motif. Les lots mixtes sont classés par type de contenu. Vous pouvez écarter un groupe et réutiliser une langue ou une fiche pour les épisodes d’une même saison.
- **Ouvrir un dossier NAS** est disponible dès l’accueil. Choisissez un partage réseau Windows, saisissez son chemin ou connectez-vous en SFTP. Le formulaire NAS s’ouvre avec ses propres champs à renseigner et propose de réutiliser la connexion SFTP active.
- L’accueil affiche les droits de publication et l’état du dossier et du client BitTorrent. Le README détaille le premier dépôt et les chemins à renseigner pour qBittorrent, ruTorrent ou Transmission sur un serveur distant.

### Analyse vidéo et titres

- Quand le média est accessible et que des données manquent, l’analyse vidéo tente de compléter les attributs à partir du fichier ou du rapport technique. Cela couvre notamment la résolution, les codecs, les langues audio, les sous-titres et la plage dynamique. Un rapport créé dans le parcours peut compléter les champs détectés sans rouvrir l’édition.
- L’analyse audio tient compte des formats réellement détectés. Un rapport contenant plusieurs codecs audio ne produit plus un codec unique dans le titre. Une langue obligatoire encore indéterminée reste à confirmer.
- Avant l’envoi, le mode guidé montre le titre actuel et le titre proposé. Vous pouvez choisir la proposition, conserver le titre actuel ou modifier le titre.
- Le titre proposé conserve les mentions présentes dans la source, dont les éditions Collector ou Extended, REMUX, les marqueurs de diffusion et le groupe de release. La ponctuation des canaux est conservée, par exemple `AC3.5.1`. Une saison peut être reprise des noms d’épisodes cohérents quand le dossier porte un nom générique.

### Fiches TMDB et demandes de contenu

- **Choisir la fiche TMDB** recherche les films et séries par titre via le site Veldra et permet de choisir un résultat avec la connexion Veldra existante, sans clé TMDB personnelle.
- La recherche des versions existantes signale les correspondances sans bloquer l’envoi. Le bilan indique si le site a confirmé le rattachement TMDB.
- Le menu facultatif **Répondre à une demande** affiche les demandes ouvertes, leur qualité et leur prime. La présélection utilise l’identifiant et le type de la fiche TMDB. Le choix reste modifiable.
- La demande sélectionnée est transmise avec le formulaire de dépôt. Si elle a fermé entre-temps, vous pouvez choisir une autre demande ou réessayer sans demande en conservant votre saisie. Le bilan rappelle que la demande et la prime sont traitées à la mise en ligne.

### Clients BitTorrent et dépôt

- Le mode guidé propose de préparer le partage dans le client avant la publication. Le bilan offre aussi un accès à l’envoi pour les torrents déjà traités. Les lots sur serveur distant utilisent le dossier de données de chaque torrent.
- La vérification des données avant démarrage du partage est prise en charge par qBittorrent, ruTorrent et Transmission selon les possibilités du client. Le bilan distingue le partage démarré, la vérification en cours et les cas à contrôler dans le client.
- Le dépôt guidé reste en attente côté Veldra. Pour les comptes autorisés à publier directement, la mise en ligne automatique dépend de la confirmation du seed par le site.

### Paquet Windows

- Le contrôle du paquet Windows vérifie la présence de l’hôte WebView2 et le démarrage du bureau. Les tests du mode guidé, des clients BitTorrent et du renommage sont exécutés dans le processus de publication.

## Veldra Upload 2.5.3

- Après une publication, le bouton « Publier un autre dossier » permet de lancer une nouvelle analyse dans la même session, sans redémarrer Veldra Upload.
- L’aperçu de publication s’ouvre correctement quand un rapport technique est généré et que la description est vide.
- En mode guidé, Veldra analyse la vidéo lorsque des codecs manquent et que le fichier est accessible. Après la création d’un NFO, une langue audio identifiée peut compléter automatiquement l’attribut manquant d’un torrent à fichier unique.
- Les titres proposés conservent les apostrophes, les virgules et le signe `&`. Les rapports MediaInfo peuvent compléter le codec, la profondeur vidéo et les canaux audio. Le marqueur `CR` est pris en charge pour les sources WEB.
- La langue renseignée dans une piste française prévaut sur une mention `VO` dans son libellé.

## Veldra Upload 2.5.2

- En mode guidé, choisissez une vidéo, un torrent ou un dossier sur la seedbox. Si le torrent de la vidéo existe déjà, Veldra le reprend. Après une création sur la seedbox, l’analyse démarre automatiquement.
- Pour un film, les indications techniques cohérentes du dossier parent complètent les attributs manquants. Le fichier et son rapport technique restent prioritaires.
- La proposition de titre reprend les données vérifiées du rapport, notamment la profondeur de couleur, le codec audio commun, la configuration des canaux et la variante française lorsqu’elle est explicitement indiquée. Un rapport qui indique plusieurs codecs audio ne donne pas de mention audio unique dans le titre.
- Le marqueur REMUX est conservé dans le titre et reconnu comme source BluRay Remux.

## Veldra Upload 2.5.1

- Lorsqu’une fiche TMDB est identifiée, Veldra Upload affiche les versions déjà présentes et signale une correspondance technique avant l’envoi.

## Veldra Upload 2.5.0

- Le mode guidé est de retour. À l’accueil, choisissez un dossier sur votre PC ou sur la seedbox. Si un dossier contient un seul fichier vidéo identifiable, l’application le présélectionne pour la création du torrent.
- L’analyse améliore la détection des pistes, des codecs et du marqueur MULTi dans le titre. Pour les packs, le rapport technique peut décrire plusieurs profils de fichiers.
- Le bilan donne accès aux dépôts en attente et à l’envoi vers le client BitTorrent. Pour ruTorrent, la taille des pièces peut être automatique ou réglée sur 8, 16 ou 32 Mio.
- Le ZIP Windows à démarrage rapide conserve les dépendances dans le dossier `_internal`. Extrayez tout le ZIP et ouvrez `veldra-upload.exe` depuis le dossier extrait. L’exécutable autonome reste disponible dans la release.

## Veldra Upload 2.2.0

- **Le mode guidé n'est plus proposé.** Il lui manque encore trop de ce que le bureau sait faire — réglages, outils, corrections manuelles — et une version incomplète coûte plus à ses utilisateurs qu'elle ne leur épargne. L'application s'ouvre donc toujours sur le bureau. Le travail continue à part et reviendra quand il tiendra la comparaison.
- Toutes les corrections des versions 2.1.16 à 2.1.24 sont conservées : connexion au client mémorisable sans dossier analysé, adresse acceptée sans « https:// », client présélectionné selon la méthode de création, avancement du calcul par ruTorrent.

## Veldra Upload 2.1.24

- **Un mode guidé, pour ne plus se demander par où commencer.** L'application s'ouvre sur une seule question : « Ouvrez le dossier à publier. » Vous y mettez tout ce que vous voulez envoyer, films, séries, n'importe quel mélange, et Veldra se charge du reste — il lit les vidéos, met les titres aux normes, crée les .torrent, cherche la fiche et l'affiche, choisit la catégorie, puis met en seed après l'envoi.
- **Ce qui est fait d'un côté, ce qui reste de l'autre.** Une fois la préparation terminée, l'écran sépare ce que Veldra a fait tout seul de ce qu'il n'a pas pu deviner. Vous ne remplissez que ce dernier, une question à la fois, et les publications déjà prêtes peuvent partir sans attendre celles qui coincent.
- **Le dossier peut être sur la seedbox.** Le mode guidé propose « Dossier sur la seedbox » quand elle est connectée, et de la connecter sinon — le bouton apparaît désormais dès la connexion, sans avoir à revenir en arrière.
- **Un dossier sans .torrent n'est plus une impasse.** S'il contient vos fichiers vidéo, Veldra propose de les créer et enchaîne tout seul sur la préparation.
- **Rien n'a disparu.** Le menu Veldra reste joignable depuis l'en-tête — paramètres, seedbox, thème, site, journal, mise à jour — et les réglages de l'analyse comme la création manuelle restent à portée de clic.
- **Le mode guidé referme la fenêtre de création quand le .torrent est prêt.** L'écran suivant s'affichait derrière elle : il fallait fermer à la main pour le découvrir, et l'application semblait bloquée.
- **Le calcul d'un .torrent par ruTorrent affiche son avancement.** La fenêtre indiquait « 0 o / 0 o » et une barre immobile pendant tout le calcul, parfois des dizaines de minutes : on la croyait figée. Elle montre désormais le temps écoulé, rafraîchi toutes les trois secondes, et une barre qui va et vient tant que la taille reste inconnue.
- **La fenêtre de connexion ouverte depuis une méthode de création propose d'emblée le bon client.** Elle s'ouvrait sur qBittorrent : une adresse ruTorrent saisie sans toucher à la liste était mémorisée sous le mauvais type, jamais retrouvée ensuite, et la demande de connexion revenait indéfiniment. Le texte d'aide dit maintenant quand le client mémorisé n'est pas celui que la méthode attend.
- **Une connexion mémorisée par « Envoyer au client » est reconnue tout de suite.** Cette voie ne prévenait pas l'interface : la fenêtre de création croyait n'avoir aucun client et redemandait de se connecter, alors que le moteur l'avait déjà.
- **L'aperçu s'ouvre tout seul après la connexion au client**, au lieu de laisser l'écran muet.
- **L'adresse du client est acceptée sans « https:// »** : collée depuis le navigateur, elle était refusée et renvoyait à l'écran de connexion.
- **La connexion au client mémorisée est reconnue même sans coffre système.** Elle n'était retenue que si Windows acceptait d'y enregistrer le mot de passe ; sinon la demande de connexion revenait sans fin et l'aperçu n'arrivait jamais. Un profil enregistré suffit désormais, et le mot de passe reste utilisable pour la session quand le coffre refuse.
- **« Aperçu avant création » ouvre la connexion au client quand elle manque**, au lieu d'une alerte qui renvoyait vers une fenêtre inaccessible.
- **On peut mémoriser la connexion au client sans avoir analysé de dossier.** Créer un .torrent sur la seedbox avec ruTorrent ou qBittorrent exige cette connexion : jusqu'ici elle ne se réglait que dans « Envoyer au client », qui refusait de s'ouvrir tant qu'aucun .torrent n'avait été analysé — donc impossible à atteindre quand on partait de ses fichiers vidéo. La fenêtre de création propose maintenant « Connecter le client maintenant », et le mode guidé propose la connexion dès l'écran d'ouverture.
- **Le client BitTorrent est joignable depuis le mode guidé.** « Connecter un client BitTorrent » apparaît à la fin de la préparation et après la publication, là où la mise en seed se décide ; l'écran d'ouverture indique si un client est déjà connecté.
- **Le retour au mode guidé est sur la barre des tâches.** Il n'est plus caché dans le menu : en mode expert, un bouton « Mode guidé » reste visible en bas de la fenêtre.
- **Le mode expert garde tout.** L'interface complète — explorateur, onglets, création manuelle, envoi au client, outils, journal — s'ouvre d'un clic en haut à droite, et le choix est retenu : cochez-le une fois, vous ouvrirez toujours dessus. Le menu Veldra ramène au mode guidé.
