// A loader stub generated over text (run as a snapshot whose screen holds spaces, $20, which
// decode as `JSR $2020`): the program copies a page of text into the screen, then copies a stub
// over the screen's last page and jumps there. The stub calls the KERNAL (SETLFS, SETNAM,
// LOAD) and starts what it loaded. Statically the screen bytes at the stub are the text's: the
// walk over them must settle, and the stub's KERNAL calls are calls, not program entries
* = $0400
        .fill $0400, $20                // the screen as the snapshot holds it: spaces
start:  ldx #0
text1:  lda text,x
        sta $0400,x
        sta $0500,x
        sta $0600,x
        sta $0700,x
        inx
        bne text1
        ldx #0
stub1:  lda stub,x
        sta $0700,x
        inx
        cpx #stub_end - stub
        bne stub1
        jmp $0700
stub:   lda #1
        ldx #8
        ldy #1
        jsr $ffba
        lda #4
        ldx #<$0780
        ldy #>$0780
        jsr $ffbd
        lda #0
        jsr $ffd5
        jmp $0801
stub_end:
        .fill $0a00 - *, 0
text:   .fill 256, $20
