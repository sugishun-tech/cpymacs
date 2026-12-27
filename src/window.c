#include "editor.h"
#include <string.h>

/* Keep a useful text area and a mode line for each ordinary window. A resize
 * below these limits changes only the presentation, never the saved tree. */
enum { MIN_WIDTH=12, MIN_HEIGHT=3, UNUSED=-2, COMBINATION=-1 };

static WindowNode empty_node(void) {
    return (WindowNode){.pane=UNUSED,.parent=-1,.first=-1,.next=-1};
}
void editor_windows_init(Editor *e) {
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)e->layout.nodes[i]=empty_node();
    e->layout.root=0;
    e->layout.nodes[0]=(WindowNode){.pane=0,.parent=-1,.first=-1,.next=-1,.weight=1};
}
static int allocate_node(WindowLayout *layout) {
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(layout->nodes[i].pane==UNUSED)return i;
    return -1;
}
static int pane_node(const WindowLayout *layout,int pane) {
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(layout->nodes[i].pane==pane)return i;
    return -1;
}
static int previous_child(const WindowLayout *layout,int parent,int child) {
    int previous=-1;
    for(int i=layout->nodes[parent].first;i>=0 && i!=child;i=layout->nodes[i].next)previous=i;
    return previous;
}
static int edge_pane(const WindowLayout *layout,int node,bool last) {
    while(layout->nodes[node].pane==COMBINATION) {
        node=layout->nodes[node].first;
        if(last)while(layout->nodes[node].next>=0)node=layout->nodes[node].next;
    }
    return layout->nodes[node].pane;
}
static void place(const WindowLayout *layout,int node,PaneRect rect,PaneRect *nodes) {
    nodes[node]=rect;
    const WindowNode *n=&layout->nodes[node];
    if(n->pane>=0)return;
    int total=0;
    for(int i=n->first;i>=0;i=layout->nodes[i].next)total+=layout->nodes[i].weight;
    int used=0,edge=0,extent=n->right?rect.width:rect.height;
    for(int i=n->first;i>=0;i=layout->nodes[i].next) {
        used+=layout->nodes[i].weight;
        int next=(int)((int64_t)extent*used/total);
        PaneRect child=rect;
        if(n->right){child.x+=edge;child.width=next-edge;}
        else{child.y+=edge;child.height=next-edge;}
        place(layout,i,child,nodes);edge=next;
    }
}
static bool geometry(const Editor *e,int rows,int cols,PaneRect *nodes) {
    PaneRect root={.width=cols,.height=rows>0?rows-1:0,.visible=true};
    place(&e->layout,e->layout.root,root,nodes);
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(e->layout.nodes[i].pane>=0 &&
        (nodes[i].width<MIN_WIDTH || nodes[i].height<MIN_HEIGHT))return false;
    return true;
}
int editor_window_rects(const Editor *e,int rows,int cols,PaneRect rects[CP_MAX_PANES]) {
    memset(rects,0,CP_MAX_PANES*sizeof(*rects));
    PaneRect nodes[CP_MAX_WINDOW_NODES];
    /* Like a bottom side window, *Completions* spans the frame even
       under a mixed split. Leave the editable tree and its weights alone. */
    int body=e->completion.focused?e->completion.origin:e->active_pane;
    if(rows<=2){
        rects[e->active_pane]=(PaneRect){.width=cols,.height=rows>1?1:0,.visible=true};
        return 1;
    }
    int extra=0;
    if(e->completions && rows>1){
        int last=e->pane_count-1;
        size_t needed=text_lines(&e->completion.buffer->text)+1;
        int height=rows-1;
        if(!e->completion.only){
            /* Four rows per editing window. Account for the top row
               occupied by Emacs's menu when capping long listings. */
            int cap=rows>6?rows-6:1;
            if((size_t)cap>needed)cap=(int)needed;
            while(cap>1 && cols>=MIN_WIDTH){
                if(geometry(e,rows-cap-1,cols,nodes)){
                    int i=0;
                    while(i<CP_MAX_WINDOW_NODES && (e->layout.nodes[i].pane<0 ||
                          nodes[i].height>=4))i++;
                    if(i==CP_MAX_WINDOW_NODES)break;
                }
                cap--;
            }
            bool cramped=last>1 && cap<7 && cap<(int)needed;
            if(cramped)cap=(rows-1)/2;
            if(cap<3 && rows>=5)cap=3;
            height=cap;
            if(cramped){
                rects[body]=(PaneRect){.width=cols,.height=rows-height-1,.visible=true};
                rects[last]=(PaneRect){.y=rows-height-1,.width=cols,.height=height,.visible=true};
                return 2;
            }
        }
        rows-=height;
        rects[last]=(PaneRect){.y=rows-1,.width=cols,.height=height,.visible=true};
        if(e->completion.only || rows<2)return 1;
        extra=1;
    }
    if(!geometry(e,rows,cols,nodes)) {
        rects[body]=(PaneRect){.width=cols,.height=rows>0?rows-1:0,.visible=true};
        return 1+extra;
    }
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(e->layout.nodes[i].pane>=0)
        rects[e->layout.nodes[i].pane]=nodes[i];
    return e->pane_count;
}
/* Capture current integer edges before altering a combination. Rounding on a
 * later resize is proportional, but splitting/deleting at this size cannot
 * rebalance an unrelated sibling or shift its edge by a cell. */
static void reweight(WindowLayout *layout,const PaneRect *nodes) {
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(layout->nodes[i].pane!=UNUSED) {
        int parent=layout->nodes[i].parent;
        if(parent>=0)layout->nodes[i].weight=layout->nodes[parent].right?nodes[i].width:nodes[i].height;
    }
}
/* Removing a combination may bring two combinations of the same orientation
 * together. Join those siblings, just as Emacs does with ordinary windows.
 * Call only after reweighting a fully visible tree: child extents then sum to
 * their parent's extent exactly. When tiny, defer this cosmetic normalization. */
static void combine(WindowLayout *layout,int node) {
    WindowNode *parent=&layout->nodes[node];
    if(parent->pane>=0)return;
    int previous=-1,i=parent->first;
    while(i>=0) {
        combine(layout,i);
        WindowNode *child=&layout->nodes[i];
        int next=child->next;
        if(child->pane==COMBINATION && child->right==parent->right) {
            int first=child->first,last=first;
            for(int c=first;c>=0;c=layout->nodes[c].next){layout->nodes[c].parent=node;last=c;}
            if(previous>=0)layout->nodes[previous].next=first;else parent->first=first;
            layout->nodes[last].next=next;layout->nodes[i]=empty_node();previous=last;
        }else previous=i;
        i=next;
    }
}
static bool prepare(Editor *e,PaneRect *nodes) {
    bool full=geometry(e,e->rows,e->cols,nodes);
    if(full){reweight(&e->layout,nodes);combine(&e->layout,e->layout.root);geometry(e,e->rows,e->cols,nodes);}
    return full;
}
int editor_split_window(Editor *e,bool right) {
    if(e->pane_count>=CP_EDIT_PANES){editor_message(e,"Window limit reached");return -1;}
    PaneRect nodes[CP_MAX_WINDOW_NODES];
    if(!geometry(e,e->rows,e->cols,nodes)){editor_message(e,"Window too small to split");return -1;}
    int node=pane_node(&e->layout,e->active_pane);
    PaneRect rect=nodes[node];int extent=right?rect.width:rect.height;
    if(extent<2*(right?MIN_WIDTH:MIN_HEIGHT)){editor_message(e,"Window too small to split");return -1;}
    prepare(e,nodes);node=pane_node(&e->layout,e->active_pane);
    WindowLayout *layout=&e->layout;WindowNode *selected=&layout->nodes[node];
    int parent=selected->parent,added=e->active_pane+1;
    int fresh=allocate_node(layout);if(fresh<0){editor_message(e,"Window limit reached");return -1;}
    /* Reserve first; unlike heap allocation, no tree mutation can fail after
     * this fixed-capacity check. At most two nodes are needed per new leaf. */
    layout->nodes[fresh]=(WindowNode){.pane=added,.parent=parent,.first=-1,.next=-1,.weight=extent/2};
    int old=-1;
    if(parent<0 || layout->nodes[parent].right!=right) {
        old=allocate_node(layout);
        if(old<0){layout->nodes[fresh]=empty_node();editor_message(e,"Window limit reached");return -1;}
    }
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(i!=fresh && layout->nodes[i].pane>=added)layout->nodes[i].pane++;
    e->panes[e->active_pane].point=editor_buffer(e)->point;
    memmove(e->panes+added+1,e->panes+added,(size_t)(e->pane_count-added)*sizeof(Pane));
    e->panes[added]=e->panes[e->active_pane];e->pane_count++;
    if(old<0) {
        layout->nodes[fresh].next=selected->next;selected->next=fresh;selected->weight=(extent+1)/2;
    }else {
        layout->nodes[old]=*selected;
        layout->nodes[old].parent=node;layout->nodes[old].weight=(extent+1)/2;layout->nodes[old].next=fresh;
        layout->nodes[fresh].parent=node;
        selected->pane=COMBINATION;selected->first=old;selected->right=right;
    }
    return added;
}
bool editor_delete_window(Editor *e) {
    if(e->pane_count==1){editor_message(e,"Cannot delete the sole window");return false;}
    PaneRect nodes[CP_MAX_WINDOW_NODES];bool full=prepare(e,nodes);
    WindowLayout *layout=&e->layout;int removed=e->active_pane;
    int node=pane_node(layout,removed),parent=layout->nodes[node].parent;
    int previous=previous_child(layout,parent,node),next=layout->nodes[node].next;
    int adjacent=previous>=0?previous:next;
    int selected=edge_pane(layout,adjacent,previous>=0);
    e->panes[removed].point=editor_buffer(e)->point;
    layout->nodes[adjacent].weight+=layout->nodes[node].weight;
    if(previous>=0)layout->nodes[previous].next=next;else layout->nodes[parent].first=next;
    layout->nodes[node]=empty_node();
    /* Collapse a parent with one surviving child, keeping its own position in
     * the grandparent. No other subtree's weight changes. */
    int child=layout->nodes[parent].first;
    if(layout->nodes[child].next<0) {
        WindowNode old=layout->nodes[parent];layout->nodes[parent]=layout->nodes[child];
        layout->nodes[parent].parent=old.parent;layout->nodes[parent].next=old.next;layout->nodes[parent].weight=old.weight;
        for(int c=layout->nodes[parent].first;c>=0;c=layout->nodes[c].next)layout->nodes[c].parent=parent;
        layout->nodes[child]=empty_node();
    }
    memmove(e->panes+removed,e->panes+removed+1,(size_t)(e->pane_count-removed-1)*sizeof(Pane));e->pane_count--;
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++)if(layout->nodes[i].pane>removed)layout->nodes[i].pane--;
    e->active_pane=selected>removed?selected-1:selected;
    Buffer *b=editor_by_id(e,e->panes[e->active_pane].buffer);
    if(b){editor_switch(e,b);b->point=e->panes[e->active_pane].point;}
    if(full){geometry(e,e->rows,e->cols,nodes);reweight(layout,nodes);combine(layout,layout->root);}
    return true;
}
void editor_only_window(Editor *e) {
    e->panes[e->active_pane].point=editor_buffer(e)->point;
    e->panes[0]=e->panes[e->active_pane];e->active_pane=0;e->pane_count=1;
    editor_windows_init(e);
}
