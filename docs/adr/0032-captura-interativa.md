# ADR 032 — Captura interativa de uma aba

A pessoa abre a página no próprio navegador e concede acesso a uma aba pelo seletor nativo. O Veridit captura um quadro em PNG ou usa o MediaRecorder para gravar vídeo WebM sem áudio. Em navegadores que oferecem Document Picture-in-Picture, os controles podem acompanhar a navegação em uma janela flutuante.

Cada mídia recebe uma prévia local e é enviada ao confirmar o salvamento. O serviço de captura exige a permissão de criação de prova no tenant ativo, valida a mídia e usa a mesma carteira das capturas automáticas. O Storage guarda a mídia e gera seu manifesto, SHA-256, PDF e ZIP pelos fluxos existentes.

A prova interativa identifica a mídia como proveniente da aba compartilhada. O endereço inicial e os horários da coleta são informados pelo navegador da pessoa. O compartilhamento de pixels não fornece o endereço das páginas visitadas depois, TLS, HTML nem IP de saída do site. O horário de armazenamento é registrado pelo serviço.

O reenvio dos mesmos dados usa a mesma referência de débito e de armazenamento. Se o armazenamento perder a resposta, a API procura a prova antes de pedir outra tentativa. Em falha sem confirmação de armazenamento, o débito pode aparecer na carteira. A mídia fica na sessão da página para tentar salvar novamente com a mesma referência.
