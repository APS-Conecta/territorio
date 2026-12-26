<?php
declare(strict_types=1);
/** SPA host page. The Vue app mounts on #territorio (script added in PageController), which holds aps-common's startup
 * screen until then.
 */
?>
<div id="territorio"><?php print_unescaped(\APS\Common\StartupScreen::html('Territorio')); ?></div>
