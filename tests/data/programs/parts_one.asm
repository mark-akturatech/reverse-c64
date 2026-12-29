// parts_one: a part loaded to $0950 by parts_loader, entered as its interrupt handler. It calls
// the loader's `helper` (which keeps X and Y), then installs its next raster handler through the
// loader's `install` routine (`ldx #<irq / ldy #>irq / jmp install`), as that handler does.
.label helper = $0900
.label install = $0904
.label exit_part = $0910
* = $0950
start:  inc $d019
        lda #1
        ldx #$05
        ldy #$07
        jsr helper
        stx $0400
        sty $0401
        lda #100
        ldx #<irq
        ldy #>irq
        jmp install
irq:    inc $d019
        lda #2
        sta $d021
        jsr exit_part
        lda #50
        ldx #<start
        ldy #>start
        jmp install
