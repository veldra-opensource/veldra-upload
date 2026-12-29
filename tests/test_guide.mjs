import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

test('la fiche TMDB accepte un lien du bon type ou un identifiant', () => {
    const ids = guide(`
        [
            tmdbIdentifier("https://www.themoviedb.org/movie/812345-black-clover", "movie"),
            tmdbIdentifier("https://www.themoviedb.org/tv/812345", "movie"),
            tmdbIdentifier(" 812345 ", "tv"),
        ].join("|");
    `);
    assert.equal(ids, "812345||812345");
});

test('la demande choisie est transmise même sans le menu dans le DOM', async () => {
    const sent = await guide(`
        guideFoot = guideWire = () => {};
        call = async (method, payload) => {
            globalThis.sent = [method, JSON.parse(payload)];
            return "";
        };
        G.requestChoices = new Map([[1, 8], [2, 0]]);
        G.requests = [{id: 5, tmdb_id: 42, tmdb_type: "movie"}];
        ui.rows.set(1, {id: 1, title: "Film", editable: true, status: "ok"});
        ui.rows.set(2, {id: 2, title: "Autre film", editable: true, status: "ok", tmdb_id: 42, tmdb_type: "movie"});
        guidePublish().then(() => JSON.stringify(globalThis.sent));
    `);
    assert.deepEqual(JSON.parse(sent), ["publishGuided", {
        1: {title: "Film", request_id: 8},
        2: {title: "Autre film", request_id: 0},
    }]);
});

test('le guide refuse d’analyser un torrent créé sous un nom différent du fichier choisi', () => {
    const outcome = guide(`
        document.querySelectorAll = () => [];
        guideError = (title, message) => { G.error = {title, message}; };
        G.expectedTorrent = "Cendrillon.1950.TRUEFRENCH.BluRay.x264-mickbef59.mkv.torrent";
        guideEvent({type: "create_done", made: 1, files: ["Cinderella (2015) Bluray-1080p.mkv.torrent"]});
        G.error.message;
    `);
    assert.match(outcome, /Attendu.*Cendrillon\.1950/);
    assert.match(outcome, /Reçu.*Cinderella \(2015\)/);
});

test('la demande est facultative et la présélection utilise les deux champs TMDB', () => {
    const views = guide(`
        const requests = [
            {id: 5, title: "Série", tmdb_id: 42, tmdb_type: "tv"},
            {id: 6, title: "Film", tmdb_id: 42, tmdb_type: "movie", resolution: "720p", bounty: 100},
        ];
        const item = {tmdb_id: "42", tmdb_type: "movie"};
        [requestSelect("empty", [], item), requestSelect("match", requests, item),
         requestSelect("manual", requests, item, 0)];
    `);
    assert.equal(views[0], '');
    assert.match(views[1], /value="6" selected>Film · 720p · prime 100 pts/);
    assert.doesNotMatch(views[2], /selected/);
});

const source = readFileSync(new URL('../veldra_ui/app.js', import.meta.url), 'utf8');

function guide(run) {
    const context = vm.createContext({ document: { addEventListener() {} } });
    vm.runInContext(source, context);
    return vm.runInContext(run, context);
}

test("le mode guidé déconnecte la seedbox et propose de la reconnecter", () => {
    const outcome = guide(`
        const disconnect = {hidden: true};
        const main = {dataset: {}};
        const sent = [];
        document.querySelector = (selector) => ({
            "#g-seedbox-off": disconnect,
            "#g-main": main,
        })[selector];
        document.querySelectorAll = () => [];
        send = (method) => sent.push(method);
        S.seedbox = {connected: true, label: "Seedbox de test"};
        renderGuide();
        const shownWhileConnected = !disconnect.hidden;
        disconnect.onclick();
        S.seedbox.connected = false;
        renderGuide();
        disconnect.onclick();
        JSON.stringify({shownWhileConnected, hiddenAfterDisconnect: disconnect.hidden,
            reconnect: main.innerHTML.includes('id="g-seedbox"'), sent});
    `);
    assert.deepEqual(JSON.parse(outcome), {
        shownWhileConnected: true,
        hiddenAfterDisconnect: true,
        reconnect: true,
        sent: ["seedboxDisconnect"],
    });
});

test('l’accès NAS lance la préparation depuis un dossier réseau ou après connexion SFTP', async () => {
    const scanned = await guide(`
        const button = {};
        const scans = [];
        let actions;
        const network = String.raw\`\\\\MonNAS\\Vidéos\`;
        document.querySelector = (selector) => ({
            "#g-nas": button,
            "#g-nas-path": {value: network},
        })[selector];
        document.querySelectorAll = () => [];
        setFolder = () => {};
        startScan = (folder) => scans.push(folder);
        modal = (options) => { actions = options.actions; return document; };
        seedboxModal = (afterConnect, nas) => {
            if (!nas) throw new Error("Connexion NAS attendue");
            S.seedbox = {home: "sftp:/partage"};
            return afterConnect();
        };
        pickRemote = async (_, start) => start + "/Vidéos";
        guideWire();
        button.onclick();
        Promise.resolve(actions.find(([label]) => label === "Dossier réseau Windows")[1]())
            .then(() => actions.find(([label]) => label === "Connexion SFTP")[1]())
            .then(() => JSON.stringify(scans));
    `);
    assert.deepEqual(JSON.parse(scanned), [String.raw`\\MonNAS\Vidéos`, 'sftp:/partage/Vidéos']);
});

test('les torrents illisibles sont repliés avec leur raison et les torrents prêts restent publiables', () => {
    const view = guide(`
        ui.connected = true;
        ui.site = "https://exemple.invalid";
        ui.status = {};
        G.phase = "report";
        for (let id = 1; id <= 172; id++) {
            const ready = id <= 13;
            ui.order.push(id);
            ui.rows.set(id, { id, file: "film-" + id + ".torrent", title: "Film " + id,
                status: ready ? "ok" : "invalid", category: ready ? "films" : "",
                editable: ready, warning: ready ? "" : "Le fichier .torrent est vide." });
        }
        guideReportHtml();
    `);
    assert.match(view, /13 publications prêtes · 0 à compléter · 159 ignoré/);
    assert.match(view, /<details[^>]*><summary>159 torrents ignorés<\/summary>/);
    assert.equal(view.match(/Le fichier \.torrent est vide\./g).length, 159);
    assert.match(view, /Rapport technique \(facultatif\)/);
    assert.doesNotMatch(view, /Répondre à la question/);
});

test('un dossier mixte se crée par contenu et une saison dans son dossier reste groupée', () => {
    assert.equal(guide(`shouldCreateSeparately([
        {name:"Film.2024.mkv"}, {name:"Série.S01", dir:true}, {name:"Livre.epub"}
    ])`), true);
    assert.equal(guide(`shouldCreateSeparately([
        {name:"Série.S01E01.mkv"}, {name:"Série.S01E02.mkv"}, {name:"Série.S01E01.srt"}
    ])`), false);
    assert.equal(guide(`shouldCreateSeparately([
        {name:"Série.S01E01.mkv"}, {name:"Autre.S01E02.mkv"}
    ])`), true);
});

test('le bilan propose l’envoi même avec un client configuré et sans seedbox', () => {
    const view = guide(`
        const footer = {};
        document.querySelector = () => footer;
        Object.assign(S, {client: {configured: true, type: "qbittorrent", types: {qbittorrent: "qBittorrent"}}});
        G.phase = "done";
        G.summary = {submitted_ids: [1]};
        guideFoot();
        [footer.innerHTML, guideDoneHtml()];
    `);
    assert.match(view[0], /Envoyer au client BitTorrent/);
    assert.match(view[1], /Envoyez les torrents publiés à qBittorrent/);
});

test('un torrent déjà traité peut être envoyé au client depuis le mode guidé', () => {
    const view = guide(`
        ui.status.already = [1, 2];
        ui.status.already_published = [1];
        ui.rows.set(2, {id: 2, title: "Refus enregistré", editable: true, status: "ok"});
        ui.order.push(2);
        ui.order.push(1, 2);
        ui.rows.set(1, { id: 1, file: "Avatar.torrent", editable: true, status: "ok" });
        ui.rows.set(2, { id: 2, file: "Vide.torrent", editable: false, status: "invalid" });
        guideReportHtml();
    `);
    assert.match(view, /data-seed-existing="1">Envoyer au client BitTorrent/);
    assert.doesNotMatch(view, /data-seed-existing="2"/);
});

test('la publication demande un titre uniquement si le choix manque ou a changé', () => {
    const ids = guide(`
        G.titles.set(3, "Titre accepté");
        G.titles.set(5, "Original");
        G.titles.set(6, "Ancienne proposition");
        guideTitleChoices([
            {id: 1, title: "Original", suggested: "Proposition"},
            {id: 2, title: "Identique", suggested: "Identique"},
            {id: 3, title: "Original", suggested: "Titre accepté"},
            {id: 4, title: "Original", suggested: ""},
            {id: 5, title: "Original", suggested: "Proposition"},
            {id: 6, title: "Original", suggested: "Nouvelle proposition"}
        ]).map(row => row.id).join(",");
    `);
    assert.equal(ids, "1,6");
});

test('le guide indique que le client vérifie les fichiers pendant l’attente', () => {
    const view = guide(`
        const footer = {};
        document.querySelector = () => footer;
        G.phase = "report";
        ui.status.tool = "client";
        guideFoot();
        footer.innerHTML;
    `);
    assert.match(view, /role="status"/);
    assert.match(view, /vérification dans le client BitTorrent en cours/);
    assert.match(view, /id="g-journal"/);
    assert.doesNotMatch(view, /id="g-publish"/);
});

test('le partage avant publication est accessible à côté de Publier', () => {
    const view = guide(`
        const footer = {};
        document.querySelector = () => footer;
        G.phase = "report";
        ui.connected = true;
        ui.status = {};
        ui.order.push(1);
        ui.rows.set(1, { id: 1, editable: true, status: "ok" });
        guideFoot();
        footer.innerHTML;
    `);
    assert.match(view, /id="g-publish"/);
    assert.match(view, /id="g-prepare-client">Préparer le partage dans le client/);
});

test('le guide propose automatiquement le partage une seule fois après l’analyse', () => {
    const prompts = guide(`
        let opened = 0;
        modal = () => { opened++; return {}; };
        G.phase = "report";
        ui.status = {can_publish: true};
        ui.order.push(1);
        ui.rows.set(1, { id: 1, editable: true, status: "ok" });
        offerGuideClientPreparation();
        offerGuideClientPreparation();
        opened;
    `);
    assert.equal(prompts, 1);
});

test("la place occupée est entourée et exclue du groupe prêt", () => {
    const view = guide(`
        const version = {id: 42, title: "Film", status: "pending",
            attributes: {resolution: ["1080p"], source: ["bluray"]},
            labels: {"langue-audio": ["VFF"]}, seeders: 3};
        const row = {id: 1, editable: true, status: "ok", place_taken: version,
            place: {resolution: ["1080p"], source: ["bluray", "web-dl"]}};
        guideBucket(row) + existingVersionsHtml([version], row);
    `);
    assert.match(view, /^fix/);
    assert.match(view, /Place prise : Film \(fiche n° 42\)/);
    assert.match(view, /place-grid__selected place-grid__taken/);
    assert.match(view, /VFF.*[\s\S]*3 seeder/);
    assert.match(view, /Libre/);
});

test("une analyse entièrement filtrée explique pourquoi l’aperçu est vide", () => {
    const title = guide(`
        renderGuide = () => {};
        guideEvent({type: "scan_done", total: 2, filtered: 2});
        G.error.title;
    `);
    assert.equal(title, "Aucun torrent retenu");
});

test("la reprise après création analyse le torrent créé même avec un filtre de visibilité", () => {
    const visibility = guide(`
        renderGuide = () => {};
        document.querySelectorAll = () => [];
        let visibility;
        startScan = (_, options) => { visibility = options.visibility; return true; };
        guideEvent({type: "create_done", made: 1, files: ["Episode.torrent"], output: "S01"});
        visibility;
    `);
    assert.equal(visibility, "all");
});

test("le bilan indique la fiche du doublon de ce compte sans compter un envoi", () => {
    const view = guide(`
        ui.rows.set(1, {id: 1, title: "Film", editable: true, status: "own_duplicate"});
        ui.order = [1];
        G.summary = {summary: "doublons de ce compte : 1", submitted_ids: [],
            own_duplicates: ["Doublon de ce compte : fiche n° 74 · Mon film"]};
        guideDoneHtml();
    `);
    assert.match(view, /fiche n° 74 · Mon film/);
    assert.match(view, /<b>0<\/b><span>envoyées/);
});
