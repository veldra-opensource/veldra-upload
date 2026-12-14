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
