// snapshot: a main loop with I clear and a raster IRQ that writes the sprite colours from a
// table, unrolled (`sta $d027+i`), as a sprite multiplexer does. The snapshot holds the colour
// registers ($00); the main line keeps that value and names the handler under `irq_writers`.
* = $fffe
        .word irq
* = $4000
start:
loop:   lda $d029
        sta $c000
        jmp loop
irq:    pha
        txa
        pha
        ldx $c001
        .for (var i = 0; i < 8; i++) {
        lda tab + i * 4,x
        sta $d027 + i
        }
        asl $d019
        pla
        tax
        pla
        rti
tab:    .fill 32, i
